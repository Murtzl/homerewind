"""Minimal Home Assistant API client: REST and one-shot WebSocket commands.

Inside the add-on, Home Assistant is reached through the Supervisor proxy at
``http://supervisor/core`` with the ``SUPERVISOR_TOKEN`` the Supervisor puts in
the environment (requires ``homeassistant_api: true`` in config.yaml).
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

DEFAULT_URL = "http://supervisor/core"
TIMEOUT = 20.0


class HAError(RuntimeError):
    """Raised when Home Assistant rejects a request or cannot be reached."""


class HAClient:
    def __init__(self, base_url: str, token: str, timeout: float = TIMEOUT) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"invalid Home Assistant URL: {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    @classmethod
    def from_env(cls, base_url: str = DEFAULT_URL) -> HAClient | None:
        """A client using the Supervisor token, or None outside an add-on."""
        token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
        return cls(base_url, token) if token else None

    @property
    def websocket_url(self) -> str:
        scheme = "wss" if self.base_url.startswith("https:") else "ws"
        return scheme + self.base_url[self.base_url.index(":") :] + "/websocket"

    def post(self, path: str, body: Any) -> Any:
        """POST JSON to ``/api/<path>`` and return the decoded response."""
        request = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            f"{self.base_url}/api/{path}",
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                raw = response.read()
        except urllib.error.HTTPError as err:
            raise HAError(f"HTTP {err.code}: {_error_text(err.read())}") from err
        except (urllib.error.URLError, OSError) as err:
            raise HAError(f"Home Assistant not reachable: {err}") from err
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    def _connect(self) -> Any:
        return connect(
            self.websocket_url,
            open_timeout=self.timeout,
            close_timeout=2,
            max_size=16 * 1024 * 1024,
        )

    def _auth(self, ws: Any) -> None:
        hello = self._recv(ws)
        if hello.get("type") != "auth_required":
            raise HAError(f"unexpected greeting: {hello.get('type')}")
        ws.send(json.dumps({"type": "auth", "access_token": self.token}))
        auth = self._recv(ws)
        if auth.get("type") != "auth_ok":
            raise HAError("authentication failed")

    def listen(
        self,
        event_type: str,
        on_event: Callable[[dict[str, Any]], None],
        stop: threading.Event,
        on_connect: Callable[[], None] | None = None,
    ) -> None:
        """Subscribe to one event type and call ``on_event`` with each event's data.

        Returns when ``stop`` is set; raises HAError when the connection fails
        or drops (e.g. Home Assistant restarts), so the caller can reconnect.
        ``on_connect`` runs once the subscription is active.
        """
        try:
            with self._connect() as ws:
                self._auth(ws)
                ws.send(json.dumps({"id": 1, "type": "subscribe_events", "event_type": event_type}))
                while True:
                    message = self._recv(ws)
                    if message.get("id") == 1 and message.get("type") == "result":
                        break
                if not message.get("success"):
                    raise HAError("subscribing to events failed")
                if on_connect is not None:
                    on_connect()
                while not stop.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        continue
                    event = message.get("event") if isinstance(message, dict) else None
                    if message.get("type") == "event" and isinstance(event, dict):
                        data = event.get("data")
                        on_event(data if isinstance(data, dict) else {})
        except (WebSocketException, OSError) as err:
            raise HAError(f"Home Assistant not reachable: {err}") from err

    def ws_command(self, command: dict[str, Any]) -> Any:
        """Open a WebSocket, authenticate, run one command and return its result."""
        try:
            with self._connect() as ws:
                self._auth(ws)
                ws.send(json.dumps({**command, "id": 1}))
                while True:
                    message = self._recv(ws)
                    if message.get("id") == 1 and message.get("type") == "result":
                        break
        except (WebSocketException, OSError, TimeoutError) as err:
            raise HAError(f"Home Assistant not reachable: {err}") from err
        if not message.get("success"):
            error = message.get("error") or {}
            raise HAError(f"{error.get('code', 'error')}: {error.get('message', 'failed')}")
        return message.get("result")

    def _recv(self, ws: Any) -> dict[str, Any]:
        raw = ws.recv(timeout=self.timeout)
        try:
            message = json.loads(raw)
        except ValueError as err:
            raise HAError("invalid message from Home Assistant") from err
        if not isinstance(message, dict):
            raise HAError("invalid message from Home Assistant")
        return message


def _error_text(raw: bytes) -> str:
    try:
        data = json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")[:200] or "request failed"
    if isinstance(data, dict) and "message" in data:
        return str(data["message"])[:200]
    return str(data)[:200]
