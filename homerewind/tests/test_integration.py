"""Tests of the Home Assistant sensor and snapshot event (v0.8). All content is synthetic."""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.server import ServerConnection, serve

from conftest import write
from homerewind import history
from homerewind.gitrepo import GitRepo
from homerewind.haapi import HAClient, HAError
from homerewind.integration import (
    DONE_EVENT,
    SENSOR,
    TRIGGER_EVENT,
    Integration,
    sensor_state,
)
from homerewind.service import SnapshotService
from homerewind.snapshot import SnapshotResult, take_snapshot
from test_restore import FakeClient

TOKEN = "fake-supervisor-token"  # noqa: S105 - synthetic


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def setup(ha_config: Path, repo_dir: Path) -> tuple[Integration, FakeClient, Clock]:
    client = FakeClient()
    clock = Clock()
    integration = Integration(GitRepo(repo_dir), client, clock=clock)  # type: ignore[arg-type]
    integration.service = SnapshotService(ha_config, repo_dir, integration)
    return integration, client, clock


def _posts(client: FakeClient, path: str) -> list[Any]:
    return [body for call, body in client.calls if call == f"POST {path}"]


def test_sensor_state(ha_config: Path, repo_dir: Path) -> None:
    assert sensor_state(GitRepo(repo_dir), [])["state"] == "unknown"
    take_snapshot(ha_config, repo_dir)
    state = sensor_state(GitRepo(repo_dir), ["fake warning"])
    snap = history.list_snapshots(GitRepo(repo_dir), limit=1)[0]
    assert state["state"] == snap.date.isoformat()
    attrs = state["attributes"]
    assert attrs["device_class"] == "timestamp"
    assert attrs["commit"] == snap.short
    assert attrs["snapshots"] == 1
    assert attrs["files_changed"] == len(snap.files) > 0
    assert attrs["warnings"] == ["fake warning"]
    assert attrs["author"] == "HomeRewind"


def test_sensor_pushed_on_commit_and_warning_change(
    ha_config: Path, setup: tuple[Integration, FakeClient, Clock]
) -> None:
    integration, client, _ = setup
    assert integration.service is not None
    integration.service.snapshot()  # first commit
    integration.service.snapshot()  # nothing changed
    assert len(_posts(client, f"states/{SENSOR}")) == 1
    integration(SnapshotResult(warnings=["fake warning"]))
    integration(SnapshotResult(warnings=["fake warning"]))
    sensor = _posts(client, f"states/{SENSOR}")
    assert len(sensor) == 2
    assert sensor[-1]["attributes"]["warnings"] == ["fake warning"]


def test_event_takes_snapshot_with_note(
    ha_config: Path, setup: tuple[Integration, FakeClient, Clock]
) -> None:
    integration, client, clock = setup
    integration.on_event({"note": "  before fake heating rework\x07 "})
    repo = integration.repo
    sha = repo.resolve("HEAD")
    assert history.notes(repo, [sha]) == {sha: "before fake heating rework"}
    assert _posts(client, f"events/{DONE_EVENT}") == [{"committed": True, "commit": sha[:7]}]

    # Nothing changed: no new commit, the note goes to the latest snapshot.
    clock.now += 60
    integration.on_event({"note": "second note"})
    assert history.count_snapshots(repo) == 1
    assert history.notes(repo, [sha]) == {sha: "second note"}
    assert _posts(client, f"events/{DONE_EVENT}")[-1] == {"committed": False, "commit": sha[:7]}


def test_event_requests_are_rate_limited(
    ha_config: Path, setup: tuple[Integration, FakeClient, Clock]
) -> None:
    integration, _client, clock = setup
    integration.on_event({})
    write(ha_config, "automations.yaml", "[]\n")
    clock.now += 1
    integration.on_event({"note": 42})  # too soon; a non-string note is ignored
    assert history.count_snapshots(integration.repo) == 1
    clock.now += 10
    integration.on_event({})
    assert history.count_snapshots(integration.repo) == 2
    assert history.notes(integration.repo, [integration.repo.resolve("HEAD")]) == {}


def test_event_reports_aborted_snapshot(
    tmp_path: Path, repo_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeClient()
    integration = Integration(GitRepo(repo_dir), client)  # type: ignore[arg-type]
    integration.service = SnapshotService(tmp_path / "missing", repo_dir)
    integration.on_event({})
    done = _posts(client, f"events/{DONE_EVENT}")
    assert done[0]["committed"] is False
    assert "snapshot aborted" in done[0]["error"]
    assert "requested snapshot failed" in capsys.readouterr().err


def test_push_failure_is_only_logged(
    ha_config: Path, repo_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeClient()

    def fail(path: str, body: Any) -> Any:
        raise HAError("Home Assistant not reachable: fake")

    client.post = fail  # type: ignore[method-assign]
    integration = Integration(GitRepo(repo_dir), client)  # type: ignore[arg-type]
    SnapshotService(ha_config, repo_dir, integration).snapshot()
    assert f"could not update {SENSOR}" in capsys.readouterr().err


# --- live WebSocket listener --------------------------------------------------


def _fake_ha_events(ws: ServerConnection) -> None:
    """Accepts a subscription and fires two snapshot requests, then waits."""
    ws.send(json.dumps({"type": "auth_required"}))
    if json.loads(ws.recv()).get("access_token") != TOKEN:
        ws.send(json.dumps({"type": "auth_invalid"}))
        return
    ws.send(json.dumps({"type": "auth_ok"}))
    sub = json.loads(ws.recv())
    assert sub == {"id": 1, "type": "subscribe_events", "event_type": TRIGGER_EVENT}
    ws.send(json.dumps({"id": 1, "type": "result", "success": True, "result": None}))
    for note in ("fake one", "fake two"):
        event = {"event_type": TRIGGER_EVENT, "data": {"note": note}}
        ws.send(json.dumps({"id": 1, "type": "event", "event": event}))
    with contextlib.suppress(Exception):
        ws.recv()  # until the client disconnects


@pytest.fixture
def ws_url() -> Iterator[str]:
    with serve(_fake_ha_events, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{server.socket.getsockname()[1]}"
        server.shutdown()


def test_listen_delivers_events(ws_url: str) -> None:
    stop = threading.Event()
    received: list[dict[str, Any]] = []
    connected = threading.Event()

    def on_event(data: dict[str, Any]) -> None:
        received.append(data)
        if len(received) == 2:
            stop.set()

    HAClient(ws_url, TOKEN, timeout=5).listen(TRIGGER_EVENT, on_event, stop, connected.set)
    assert connected.is_set()
    assert received == [{"note": "fake one"}, {"note": "fake two"}]


def test_listen_auth_failure(ws_url: str) -> None:
    with pytest.raises(HAError, match="authentication failed"):
        HAClient(ws_url, "wrong", timeout=5).listen(TRIGGER_EVENT, print, threading.Event())


def test_run_pushes_sensor_on_connect_and_handles_events(
    ha_config: Path, repo_dir: Path, ws_url: str
) -> None:
    client = HAClient(ws_url, TOKEN, timeout=5)
    posts: list[tuple[str, Any]] = []
    client.post = lambda path, body: posts.append((path, body))  # type: ignore[method-assign]
    integration = Integration(GitRepo(repo_dir), client)
    integration.service = SnapshotService(ha_config, repo_dir, integration)
    stop = threading.Event()
    thread = integration.start(stop)
    for _ in range(100):
        if sum(1 for p, _ in posts if p == f"events/{DONE_EVENT}") >= 2:
            break
        stop.wait(0.1)
    stop.set()
    thread.join(timeout=5)
    paths = [p for p, _ in posts]
    assert paths[0] == f"states/{SENSOR}"  # on connect, before any snapshot
    assert paths.count(f"events/{DONE_EVENT}") == 2
    sha = GitRepo(repo_dir).resolve("HEAD")
    # The second request came within the rate limit: same snapshot, its note wins.
    assert history.notes(GitRepo(repo_dir), [sha]) == {sha: "fake two"}
