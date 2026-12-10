"""Home Assistant integration without a custom component: a sensor and an event.

- ``sensor.homerewind_last_snapshot`` is set through the REST states API: its
  state is the time of the latest snapshot, its attributes describe it. Such
  entities are not stored by Home Assistant, so the sensor is set again
  whenever the event connection is (re)established, which happens after every
  Home Assistant restart.
- Firing the event ``homerewind_snapshot`` (e.g. the ``event`` action in a
  script, before a big change) takes a snapshot right away. An optional
  ``note`` in the event data is attached to it. When done, HomeRewind fires
  ``homerewind_snapshot_taken``.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from homerewind import history
from homerewind.gitrepo import GitError, GitRepo
from homerewind.haapi import HAClient, HAError
from homerewind.service import SnapshotService
from homerewind.snapshot import SnapshotAborted, SnapshotResult

SENSOR = "sensor.homerewind_last_snapshot"
TRIGGER_EVENT = "homerewind_snapshot"
DONE_EVENT = "homerewind_snapshot_taken"
# Requests closer together than this are answered by the previous snapshot.
MIN_TRIGGER_GAP = 5.0
RECONNECT_DELAYS = (5.0, 10.0, 30.0, 60.0)
MAX_WARNINGS = 10


def sensor_state(repo: GitRepo, warnings: list[str]) -> dict[str, Any]:
    """State and attributes of the sensor, from the latest commit."""
    attributes: dict[str, Any] = {
        "friendly_name": "HomeRewind last snapshot",
        "icon": "mdi:history",
        "device_class": "timestamp",
        "snapshots": history.count_snapshots(repo),
        "warnings": warnings[:MAX_WARNINGS],
    }
    latest = history.list_snapshots(repo, limit=1)
    if not latest:
        return {"state": "unknown", "attributes": attributes}
    snap = latest[0]
    attributes.update(
        {
            "commit": snap.short,
            "subject": snap.subject,
            "files_changed": len(snap.files),
            "files": [f.path for f in snap.files][:20],
            "author": snap.author,
        }
    )
    return {"state": snap.date.isoformat(), "attributes": attributes}


class Integration:
    """Keeps the sensor current and answers snapshot requests from Home Assistant."""

    def __init__(
        self,
        repo: GitRepo,
        client: HAClient,
        service: SnapshotService | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.repo = repo
        self.client = client
        self.service = service
        self._clock = clock
        self._warnings: list[str] = []
        self._last_trigger: float | None = None
        self._push_lock = threading.Lock()

    # --- sensor -------------------------------------------------------------

    def push(self) -> None:
        """Set the sensor in Home Assistant; failures are only logged."""
        with self._push_lock:
            try:
                self.client.post(f"states/{SENSOR}", sensor_state(self.repo, self._warnings))
            except (HAError, GitError, OSError, ValueError) as err:
                print(f"WARNING: could not update {SENSOR}: {err}", file=sys.stderr)

    def __call__(self, result: SnapshotResult) -> None:
        """Snapshot report hook: update the sensor when something changed."""
        warnings_changed = result.warnings != self._warnings
        self._warnings = list(result.warnings)
        if result.committed or warnings_changed:
            self.push()

    # --- snapshot requests --------------------------------------------------

    def on_event(self, data: dict[str, Any]) -> None:
        """Handle one ``homerewind_snapshot`` event."""
        if self.service is None:
            return
        raw_note = data.get("note")
        note = history.clean_note(raw_note) if isinstance(raw_note, str) else ""
        now = self._clock()
        recent = self._last_trigger is not None and now - self._last_trigger < MIN_TRIGGER_GAP
        self._last_trigger = now
        done: dict[str, Any] = {"committed": False}
        try:
            if not recent:
                result = self.service.snapshot()
                done["committed"] = result.committed
            sha = self.repo.resolve("HEAD")
            if note:
                history.set_note(self.repo, sha, note)
            done["commit"] = sha[:7]
            print(
                f"Snapshot requested by Home Assistant: {sha[:7]}"
                + (" (note added)" if note else ""),
                flush=True,
            )
        except SnapshotAborted as err:
            done["error"] = f"snapshot aborted: {err}"
        except GitError as err:
            done["error"] = str(err)
        if "error" in done:
            print(f"ERROR: requested snapshot failed: {done['error']}", file=sys.stderr)
        try:
            self.client.post(f"events/{DONE_EVENT}", done)
        except HAError as err:
            print(f"WARNING: could not fire {DONE_EVENT}: {err}", file=sys.stderr)

    def _safe_on_event(self, data: dict[str, Any]) -> None:
        try:
            self.on_event(data)
        except Exception as err:  # a bad request must not drop the connection
            print(f"ERROR: snapshot request failed: {err}", file=sys.stderr)

    def run(self, stop: threading.Event) -> None:
        """Listen for snapshot requests until ``stop`` is set, reconnecting as needed."""
        failures = 0
        while not stop.is_set():
            connected = False

            def on_connect() -> None:
                nonlocal connected, failures
                connected, failures = True, 0
                self.push()

            try:
                self.client.listen(TRIGGER_EVENT, self._safe_on_event, stop, on_connect)
            except HAError as err:
                if failures == 0 and connected:
                    print(f"Lost connection to Home Assistant ({err}), reconnecting", flush=True)
                elif failures == 0:
                    print(f"WARNING: cannot listen for snapshot requests: {err}", file=sys.stderr)
            except Exception as err:
                print(f"WARNING: event listener failed: {err}", file=sys.stderr)
            if not connected:
                failures += 1
            stop.wait(RECONNECT_DELAYS[min(failures, len(RECONNECT_DELAYS) - 1)])

    def start(self, stop: threading.Event) -> threading.Thread:
        thread = threading.Thread(target=self.run, args=(stop,), name="ha-events", daemon=True)
        thread.start()
        return thread
