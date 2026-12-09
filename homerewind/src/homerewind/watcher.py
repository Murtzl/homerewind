"""Watch the config folder and take a snapshot shortly after tracked files change.

Home Assistant rewrites ``.storage`` files in several steps, and a user editing
automations in the UI saves several times in a row. Changes are therefore
debounced: a snapshot is taken once the tracked files have been quiet for
``quiet`` seconds, or at the latest ``max_wait`` seconds after the first change.
A slow periodic snapshot catches anything the watcher missed.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

import watchfiles

from homerewind.tracking import extra_watch_dirs, is_tracked

MODES = ("auto", "inotify", "polling")

# Poll interval when inotify is not used. Only the config folder and
# ``.storage`` are scanned (not recursively), so this is cheap.
DEFAULT_POLL_DELAY_MS = 5000


@dataclass
class Debouncer:
    """Decides when a snapshot is due. Pure logic, times come from the caller."""

    quiet: float
    max_wait: float
    interval: float | None
    last_snapshot: float = 0.0
    first_change: float | None = None
    last_change: float | None = None

    def change(self, now: float) -> None:
        if self.first_change is None:
            self.first_change = now
        self.last_change = now

    def snapshot_done(self, now: float) -> None:
        self.last_snapshot = now
        self.first_change = None
        self.last_change = None

    def _deadlines(self) -> dict[str, float]:
        deadlines: dict[str, float] = {}
        if self.first_change is not None and self.last_change is not None:
            deadlines["change"] = min(
                self.last_change + self.quiet, self.first_change + self.max_wait
            )
        if self.interval is not None:
            deadlines["fallback"] = self.last_snapshot + self.interval
        return deadlines

    def due(self, now: float) -> str | None:
        """Return why a snapshot is due now ("change" or "fallback"), or None."""
        for reason, deadline in self._deadlines().items():
            if now >= deadline:
                return reason
        return None

    def next_deadline(self) -> float | None:
        deadlines = self._deadlines()
        return min(deadlines.values()) if deadlines else None


@dataclass
class WatcherFailed:
    """Put on the event queue when the watcher thread stops with an error."""

    mode: str
    error: BaseException


@dataclass
class EventSource:
    """Runs watchfiles in a background thread and feeds changed paths into a queue."""

    source: Path
    events: queue.Queue[set[str] | WatcherFailed]
    stop: threading.Event
    poll_delay_ms: int = DEFAULT_POLL_DELAY_MS
    extra: tuple[str, ...] = ()
    _threads: list[threading.Thread] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        # watchfiles reports paths under the folder as it was given; resolve
        # it so relative paths and symlinks still match in _relevant().
        self.source = self.source.resolve()

    def watch_paths(self) -> tuple[list[Path], list[Path]]:
        """Folders to watch: (non-recursively, recursively)."""
        flat_rel, deep_rel = extra_watch_dirs(self.extra)
        flat = [self.source, self.source / ".storage"]
        flat += [self.source / rel for rel in sorted(flat_rel) if rel]
        deep = [self.source / rel for rel in sorted(deep_rel)]
        # A folder watched recursively needs no flat watch of its own.
        flat = [p for p in flat if not any(p == d or d in p.parents for d in deep)]

        def usable(path: Path) -> bool:
            # Never follow a symlink out of the config folder.
            return path.is_dir() and not path.is_symlink()

        # The config folder itself is always watched (watchfiles copes with a
        # missing folder, and the fallback snapshot covers it).
        flat = [p for p in dict.fromkeys(flat) if p == self.source or usable(p)]
        return flat, [p for p in deep if p == self.source or usable(p)]

    def _relevant(self, _change: watchfiles.Change, path: str) -> bool:
        try:
            rel = Path(path).relative_to(self.source).as_posix()
        except ValueError:
            return False
        return is_tracked(rel, self.extra)

    def start(self, mode: str) -> None:
        if mode not in ("inotify", "polling"):
            raise ValueError(f"unknown watcher mode {mode!r}")
        flat, deep = self.watch_paths()
        self._threads = []
        for paths, recursive in ((flat, False), (deep, True)):
            if not paths:
                continue
            thread = threading.Thread(
                target=self._run,
                args=(mode, paths, recursive),
                name=f"watcher-{mode}{'-recursive' if recursive else ''}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def _run(self, mode: str, paths: list[Path], recursive: bool) -> None:
        try:
            for changes in watchfiles.watch(
                *paths,
                watch_filter=self._relevant,
                debounce=500,
                stop_event=self.stop,
                force_polling=mode == "polling",
                poll_delay_ms=self.poll_delay_ms,
                recursive=recursive,
                raise_interrupt=False,
                ignore_permission_denied=True,
            ):
                rels = {Path(p).relative_to(self.source).as_posix() for _, p in changes}
                self.events.put(rels)
        except Exception as err:
            self.events.put(WatcherFailed(mode, err))
            return
        if not self.stop.is_set():
            self.events.put(WatcherFailed(mode, RuntimeError("watcher stopped unexpectedly")))


def run_watch(
    source: Path,
    snapshot: Callable[[], object],
    *,
    mode: str = "auto",
    quiet: float = 10.0,
    max_wait: float = 60.0,
    interval: float | None = 3600.0,
    poll_delay_ms: int = DEFAULT_POLL_DELAY_MS,
    extra: tuple[str, ...] = (),
    stop: threading.Event | None = None,
    out: TextIO,
    err: TextIO,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Take a snapshot now, then after every burst of changes, until ``stop`` is set.

    ``snapshot`` must not raise; it reports its own errors. ``interval`` is the
    fallback period in seconds (None disables it).
    """
    if mode not in MODES:
        raise ValueError(f"unknown watch mode {mode!r}")
    stop = stop or threading.Event()
    events: queue.Queue[set[str] | WatcherFailed] = queue.Queue()
    source_events = EventSource(source, events, stop, poll_delay_ms, extra)

    current = "inotify" if mode == "auto" else mode
    source_events.start(current)
    fallback = f"every {interval / 60:g} min" if interval is not None else "off"
    print(
        f"Watching {source} ({current}), fallback snapshot {fallback}"
        + (f", extra files: {', '.join(extra)}" if extra else ""),
        file=out,
        flush=True,
    )

    debouncer = Debouncer(quiet=quiet, max_wait=max_wait, interval=interval)
    snapshot()
    debouncer.snapshot_done(clock())

    while not stop.is_set():
        now = clock()
        if debouncer.due(now) is not None:
            snapshot()
            debouncer.snapshot_done(clock())
            continue
        deadline = debouncer.next_deadline()
        timeout = 1.0 if deadline is None else min(max(deadline - now, 0.0), 1.0)
        try:
            item = events.get(timeout=timeout)
        except queue.Empty:
            continue
        if isinstance(item, WatcherFailed):
            if stop.is_set():
                break
            if mode == "auto" and item.mode == "inotify":
                print(
                    f"WARNING: file watcher failed ({item.error}), switching to polling",
                    file=err,
                    flush=True,
                )
                current = "polling"
                source_events.start(current)
            else:
                print(
                    f"ERROR: file watcher failed ({item.error}), "
                    "only the fallback snapshot is active",
                    file=err,
                    flush=True,
                )
                if interval is None:
                    debouncer.interval = 300.0
            continue
        debouncer.change(clock())
