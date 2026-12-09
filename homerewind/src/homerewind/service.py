"""Serialises snapshots between the file watcher and the web UI.

The watcher and the web UI run in different threads of one process. Both take
snapshots (the UI right before a rollback), so they share one lock. The UI can
also announce a change it is about to cause: the next snapshot that touches
that file is then credited to the user who asked for it.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from homerewind.snapshot import Attribution, SnapshotResult, take_snapshot

# How long an announced change waits for its snapshot. Home Assistant writes
# UI helpers to disk about 10 s after a change, the watcher waits another 10 s.
EXPECT_TTL = 300.0


@dataclass
class _Expected:
    path: str
    attribution: Attribution
    until: float


class SnapshotService:
    """Takes snapshots one at a time and reports every result."""

    def __init__(
        self,
        source: Path,
        repo: Path,
        report: Callable[[SnapshotResult], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        extra: tuple[str, ...] = (),
    ) -> None:
        self.source = source
        self.repo = repo
        self.extra = extra
        self._report = report
        self._clock = clock
        self._lock = threading.Lock()
        self._expected: list[_Expected] = []

    def expect(self, path: str, attribution: Attribution, ttl: float = EXPECT_TTL) -> None:
        """Credit the next snapshot that changes ``path`` with ``attribution``."""
        with self._lock:
            self._expected.append(_Expected(path, attribution, self._clock() + ttl))

    def _attribute(self, paths: list[str]) -> Attribution | None:
        now = self._clock()
        self._expected = [e for e in self._expected if e.until > now]
        matches = [e for e in self._expected if e.path in paths]
        if not matches:
            return None
        for match in matches:
            self._expected.remove(match)
        if len(matches) == 1:
            return matches[0].attribution
        first = matches[0].attribution
        return Attribution(
            name=first.name,
            email=first.email,
            subject=f"{first.subject} (and {len(matches) - 1} more)",
            details="\n".join(m.attribution.subject for m in matches),
        )

    def snapshot(self) -> SnapshotResult:
        """Take a snapshot now. Raises SnapshotAborted or GitError like take_snapshot."""
        with self._lock:
            result = take_snapshot(self.source, self.repo, self._attribute, self.extra)
        if self._report is not None:
            self._report(result)
        return result
