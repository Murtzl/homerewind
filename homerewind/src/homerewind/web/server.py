"""Run the web UI with uvicorn in a background thread."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterable
from pathlib import Path

import uvicorn

from homerewind.haapi import HAClient
from homerewind.service import SnapshotService
from homerewind.web.app import create_app


class UiServer:
    """uvicorn in a daemon thread, so it can run next to the file watcher."""

    def __init__(
        self,
        repo_path: Path,
        host: str,
        port: int,
        allowed_clients: Iterable[str] | None = None,
        *,
        source: Path | None = None,
        service: SnapshotService | None = None,
        client: HAClient | None = None,
    ) -> None:
        config = uvicorn.Config(
            create_app(repo_path, allowed_clients, source=source, service=service, client=client),
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
            lifespan="off",
            server_header=False,
        )
        self.server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._run, name="web-ui", daemon=True)

    def _run(self) -> None:
        # uvicorn calls sys.exit() when it cannot bind; that only ends this thread.
        with contextlib.suppress(SystemExit):
            self.server.run()

    def start(self, timeout: float = 10.0) -> bool:
        """Start serving; return False if the server did not come up in time."""
        self._thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.server.started:
                return True
            if not self._thread.is_alive():
                return False
            time.sleep(0.05)
        return self.server.started

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def stop(self, timeout: float = 5.0) -> None:
        self.server.should_exit = True
        if self._thread.is_alive():
            self._thread.join(timeout)
