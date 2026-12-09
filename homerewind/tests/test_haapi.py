"""Tests of the Home Assistant API client against small local fake servers."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from websockets.sync.server import ServerConnection, serve

from homerewind.haapi import HAClient, HAError

TOKEN = "fake-supervisor-token"  # noqa: S105 - synthetic


class _FakeRest(BaseHTTPRequestHandler):
    received: list[tuple[str, str | None, Any]] = []  # noqa: RUF012

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        self.received.append((self.path, self.headers.get("Authorization"), body))
        if self.path.endswith("/bad"):
            status, payload = 400, {"message": "Message malformed: fake error"}
        else:
            status, payload = 200, {"result": "ok"}
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def rest_url() -> Iterator[str]:
    _FakeRest.received = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeRest)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _fake_ha_websocket(ws: ServerConnection) -> None:
    """Speaks just enough of Home Assistant's WebSocket protocol."""
    ws.send(json.dumps({"type": "auth_required", "ha_version": "2099.1.0"}))
    auth = json.loads(ws.recv())
    if auth.get("access_token") != TOKEN:
        ws.send(json.dumps({"type": "auth_invalid", "message": "Invalid access token"}))
        return
    ws.send(json.dumps({"type": "auth_ok", "ha_version": "2099.1.0"}))
    command = json.loads(ws.recv())
    # An unrelated event first, as Home Assistant may send them at any time.
    ws.send(json.dumps({"id": 99, "type": "event", "event": {}}))
    if command["type"] == "fake/fail":
        reply = {"code": "not_found", "message": "Unable to find fake"}
        ws.send(
            json.dumps({"id": command["id"], "type": "result", "success": False, "error": reply})
        )
    else:
        ws.send(
            json.dumps({"id": command["id"], "type": "result", "success": True, "result": command})
        )


@pytest.fixture
def ws_url() -> Iterator[str]:
    with serve(_fake_ha_websocket, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.socket.getsockname()[1]
        yield f"http://127.0.0.1:{port}"
        server.shutdown()


def test_post_sends_token_and_json(rest_url: str) -> None:
    client = HAClient(rest_url, TOKEN)
    assert client.post("config/automation/config/1", {"id": "1"}) == {"result": "ok"}
    assert _FakeRest.received == [
        ("/api/config/automation/config/1", f"Bearer {TOKEN}", {"id": "1"})
    ]


def test_post_error_carries_message(rest_url: str) -> None:
    with pytest.raises(HAError, match="HTTP 400: Message malformed: fake error"):
        HAClient(rest_url, TOKEN).post("config/automation/config/bad", {})


def test_post_unreachable() -> None:
    with pytest.raises(HAError, match="not reachable"):
        HAClient("http://127.0.0.1:9", TOKEN, timeout=2).post("x", {})


def test_ws_command(ws_url: str) -> None:
    result = HAClient(ws_url, TOKEN).ws_command({"type": "fake/ok", "value": 1})
    assert result == {"type": "fake/ok", "value": 1, "id": 1}


def test_ws_command_error(ws_url: str) -> None:
    with pytest.raises(HAError, match="not_found: Unable to find fake"):
        HAClient(ws_url, TOKEN).ws_command({"type": "fake/fail"})


def test_ws_auth_failure(ws_url: str) -> None:
    with pytest.raises(HAError, match="authentication failed"):
        HAClient(ws_url, "wrong").ws_command({"type": "fake/ok"})


def test_urls_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (
        HAClient("http://supervisor/core", TOKEN).websocket_url == "ws://supervisor/core/websocket"
    )
    assert HAClient("https://ha.invalid/", TOKEN).websocket_url == "wss://ha.invalid/websocket"
    with pytest.raises(ValueError, match="invalid"):
        HAClient("file:///etc/passwd", TOKEN)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    assert HAClient.from_env() is None
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    client = HAClient.from_env()
    assert client is not None
    assert client.base_url == "http://supervisor/core"
