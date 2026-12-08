"""Tests of the debounce logic and the file watcher. All content is synthetic."""

from __future__ import annotations

import io
import os
import queue
import threading
import time
from pathlib import Path

import pytest

from conftest import write
from homerewind import watcher as watcher_module
from homerewind.cli import main
from homerewind.gitrepo import GitRepo
from homerewind.watcher import Debouncer, EventSource, WatcherFailed, run_watch

# --- Debouncer (pure logic, fake times) ------------------------------------


def test_nothing_due_without_changes() -> None:
    d = Debouncer(quiet=10, max_wait=60, interval=None)
    d.snapshot_done(0)
    assert d.due(1000) is None
    assert d.next_deadline() is None


def test_snapshot_after_quiet_period() -> None:
    d = Debouncer(quiet=10, max_wait=60, interval=None)
    d.snapshot_done(0)
    d.change(100)
    assert d.due(109) is None
    assert d.next_deadline() == 110
    assert d.due(110) == "change"


def test_burst_is_one_snapshot() -> None:
    d = Debouncer(quiet=10, max_wait=60, interval=None)
    d.snapshot_done(0)
    for t in (100, 103, 106, 109):
        d.change(t)
        assert d.due(t) is None
    assert d.due(118) is None
    assert d.due(119) == "change"
    d.snapshot_done(119)
    assert d.due(200) is None


def test_max_wait_caps_a_never_ending_burst() -> None:
    d = Debouncer(quiet=10, max_wait=60, interval=None)
    d.snapshot_done(0)
    for t in range(100, 160, 5):
        d.change(t)
        assert d.due(t) is None
    d.change(160)
    assert d.due(160) == "change"


def test_fallback_interval() -> None:
    d = Debouncer(quiet=10, max_wait=60, interval=3600)
    d.snapshot_done(0)
    assert d.due(3599) is None
    assert d.next_deadline() == 3600
    assert d.due(3600) == "fallback"
    d.snapshot_done(3600)
    assert d.next_deadline() == 7200


def test_change_snapshot_resets_fallback() -> None:
    d = Debouncer(quiet=10, max_wait=60, interval=3600)
    d.snapshot_done(0)
    d.change(3000)
    assert d.due(3010) == "change"
    d.snapshot_done(3010)
    assert d.due(3600) is None
    assert d.next_deadline() == 6610


# --- EventSource (real watchfiles in a tmp folder) --------------------------


def _collect(events: queue.Queue[set[str] | WatcherFailed], timeout: float) -> set[str]:
    seen: set[str] = set()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            item = events.get(timeout=0.1)
        except queue.Empty:
            if seen:
                break
            continue
        assert not isinstance(item, WatcherFailed), item.error
        seen |= item
    return seen


@pytest.mark.parametrize("mode", ["inotify", "polling"])
def test_event_source_reports_only_tracked_files(ha_config: Path, mode: str) -> None:
    events: queue.Queue[set[str] | WatcherFailed] = queue.Queue()
    stop = threading.Event()
    # A relative path must work too (watchfiles reports absolute paths).
    rel_source = Path(os.path.relpath(ha_config))
    source = EventSource(rel_source, events, stop, poll_delay_ms=100)
    source.start(mode)
    try:
        time.sleep(1.5)  # let the watcher finish its initial scan
        write(ha_config, "secrets.yaml", "fake_password: not-real\n")
        write(ha_config, ".storage/core.restore_state", "{}\n")
        write(ha_config, "notes.txt", "not tracked\n")
        write(ha_config, "automations.yaml", "[]\n")
        write(ha_config, ".storage/input_boolean", '{"data": {"items": []}}\n')
        seen = _collect(events, timeout=10)
    finally:
        stop.set()
    assert seen == {"automations.yaml", ".storage/input_boolean"}


def _fail_inotify(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make watchfiles fail like an unusable inotify, while polling still works."""
    real_watch = watcher_module.watchfiles.watch

    def watch(*args, **kwargs):
        if not kwargs.get("force_polling"):
            raise OSError("inotify not available (simulated)")
        return real_watch(*args, **kwargs)

    monkeypatch.setattr(watcher_module.watchfiles, "watch", watch)


def test_event_source_failure_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fail_inotify(monkeypatch)
    events: queue.Queue[set[str] | WatcherFailed] = queue.Queue()
    stop = threading.Event()
    EventSource(tmp_path, events, stop).start("inotify")
    item = events.get(timeout=10)
    stop.set()
    assert isinstance(item, WatcherFailed)
    assert item.mode == "inotify"


# --- run_watch end to end ----------------------------------------------------


def _wait_for(condition, timeout: float = 15) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_run_watch_snapshots_on_start_and_after_changes(ha_config: Path, repo_dir: Path) -> None:
    from homerewind.snapshot import take_snapshot

    calls: list[float] = []

    def snapshot() -> None:
        calls.append(time.monotonic())
        take_snapshot(ha_config, repo_dir)

    stop = threading.Event()
    out, err = io.StringIO(), io.StringIO()
    thread = threading.Thread(
        target=run_watch,
        args=(ha_config.resolve(), snapshot),
        kwargs={
            "mode": "polling",
            "quiet": 0.5,
            "max_wait": 5,
            "interval": None,
            "poll_delay_ms": 100,
            "stop": stop,
            "out": out,
            "err": err,
        },
    )
    thread.start()
    try:
        assert _wait_for(lambda: len(calls) == 1)
        time.sleep(1.5)  # let the watcher finish its initial scan
        # A burst of saves ends up as one snapshot.
        for i in range(3):
            write(ha_config, "scenes.yaml", f"- id: fake_{i}\n  name: Fake\n  entities: {{}}\n")
            time.sleep(0.15)
        assert _wait_for(lambda: len(calls) == 2)
        time.sleep(1.5)
        assert len(calls) == 2
    finally:
        stop.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert "(polling)" in out.getvalue()
    assert err.getvalue() == ""
    commits = GitRepo(repo_dir).log(10)
    assert len(commits) == 2


def test_auto_mode_falls_back_to_polling(ha_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fail_inotify(monkeypatch)
    out, err = io.StringIO(), io.StringIO()
    stop = threading.Event()
    calls: list[int] = []
    thread = threading.Thread(
        target=run_watch,
        args=(ha_config.resolve(), lambda: calls.append(1)),
        kwargs={
            "mode": "auto",
            "quiet": 0.3,
            "interval": None,
            "poll_delay_ms": 100,
            "stop": stop,
            "out": out,
            "err": err,
        },
    )
    thread.start()
    try:
        assert _wait_for(lambda: "switching to polling" in err.getvalue())
        time.sleep(1.5)  # let the watcher finish its initial scan
        write(ha_config, "automations.yaml", "[]\n")
        assert _wait_for(lambda: len(calls) == 2)
    finally:
        stop.set()
        thread.join(timeout=5)
    assert "ERROR" not in err.getvalue()


def test_watch_rejects_unknown_mode(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["watch", "--mode", "fsevents"])
    assert "invalid choice" in capsys.readouterr().err
