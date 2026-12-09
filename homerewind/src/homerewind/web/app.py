"""Read-only web UI, served through Home Assistant ingress.

Every link in the templates is relative to a ``<base href>`` built from the
``X-Ingress-Path`` header, so the UI works under the per-install ingress path.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from homerewind import __version__, history
from homerewind.gitrepo import GitError, GitRepo

PAGE_SIZE = 30
# A snapshot's diffs are shown expanded right away when it is this small.
OPEN_MAX_FILES = 5
OPEN_MAX_LINES = 400

_HERE = Path(__file__).parent
_INGRESS_PATH_RE = re.compile(r"/api/hassio_ingress/[A-Za-z0-9_-]+")
_SEARCH_MODES = ("content", "file")

_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "frame-ancestors 'self'; form-action 'self'; base-uri 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _relative_time(value: datetime) -> str:
    seconds = int((datetime.now(UTC) - value).total_seconds())
    units = (
        (86400 * 365, "year"),
        (86400 * 30, "month"),
        (86400, "day"),
        (3600, "hour"),
        (60, "minute"),
    )
    for size, unit in units:
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"


def _templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(_HERE / "templates"))
    templates.env.filters["ago"] = _relative_time
    templates.env.filters["datetime"] = lambda d: d.strftime("%Y-%m-%d %H:%M:%S")
    templates.env.globals["version"] = __version__
    return templates


def _base_href(request: Request) -> str:
    ingress = request.headers.get("x-ingress-path", "")
    if not _INGRESS_PATH_RE.fullmatch(ingress):
        ingress = ""
    return ingress + "/"


def create_app(repo_path: Path, allowed_clients: Iterable[str] | None = None) -> FastAPI:
    """Build the UI app. ``allowed_clients``: client IPs to accept (None = any)."""
    repo = GitRepo(repo_path)
    templates = _templates()
    allowed = set(allowed_clients) if allowed_clients is not None else None

    app = FastAPI(
        title="HomeRewind", version=__version__, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.mount("/static", StaticFiles(directory=_HERE / "static"), name="static")

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        client = request.client.host if request.client else None
        if allowed is not None and client not in allowed:
            return PlainTextResponse("Forbidden", status_code=403)
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    def render(request: Request, name: str, status_code: int = 200, **context: Any) -> HTMLResponse:
        context.setdefault("base_href", _base_href(request))
        context.setdefault("total", history.count_snapshots(repo))
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def not_found(request: Request, message: str) -> HTMLResponse:
        return render(request, "error.html", status_code=404, message=message)

    def search_params(q: str, mode: str) -> dict[str, str | None]:
        q = q.strip()[:200]
        if not q:
            return {}
        if mode == "file":
            return {"path_query": q}
        return {"content": q}

    def rows_context(
        skip: int, q: str = "", mode: str = "content", path: str = ""
    ) -> dict[str, Any]:
        error = None
        try:
            snapshots = history.list_snapshots(
                repo,
                skip=skip,
                limit=PAGE_SIZE + 1,
                path=path or None,
                **search_params(q, mode),
            )
        except GitError:
            snapshots, error = [], "The search could not be run. Try a different text."
        return {
            "snapshots": snapshots[:PAGE_SIZE],
            "more": len(snapshots) > PAGE_SIZE,
            "next_skip": skip + PAGE_SIZE,
            "first_page": skip == 0,
            "q": q,
            "mode": mode,
            "path": path,
            "error": error,
        }

    @app.get("/", response_class=HTMLResponse)
    def timeline(request: Request, q: str = "", mode: str = "content") -> HTMLResponse:
        if mode not in _SEARCH_MODES:
            mode = "content"
        return render(request, "timeline.html", **rows_context(0, q, mode))

    @app.get("/snapshots", response_class=HTMLResponse)
    def more_rows(
        request: Request, skip: int = 0, q: str = "", mode: str = "content", path: str = ""
    ) -> HTMLResponse:
        if mode not in _SEARCH_MODES:
            mode = "content"
        if path and not history.valid_path(path):
            return not_found(request, "Unknown file.")
        return render(request, "_rows.html", **rows_context(max(skip, 0), q, mode, path))

    @app.get("/history", response_class=HTMLResponse)
    def file_history(request: Request, path: str = "") -> HTMLResponse:
        if not history.valid_path(path):
            return not_found(request, "Unknown file.")
        context = rows_context(0, path=path)
        if not context["snapshots"]:
            return not_found(request, f"No snapshot ever changed {path}.")
        return render(request, "history.html", **context)

    @app.get("/files", response_class=HTMLResponse)
    def files(request: Request) -> HTMLResponse:
        return render(request, "files.html", files=history.tracked_files(repo))

    @app.get("/snapshot/{ref}", response_class=HTMLResponse)
    def snapshot(request: Request, ref: str) -> HTMLResponse:
        try:
            sha = history.resolve_snapshot(repo, ref)
        except history.NotFound:
            return not_found(request, f"Snapshot {ref} does not exist.")
        stats = history.file_stats(repo, sha)
        expand = len(stats) <= OPEN_MAX_FILES
        return render(
            request,
            "snapshot.html",
            snapshot=history.get_snapshot(repo, sha),
            stats=stats,
            open_paths={s.path for s in stats if expand and s.added + s.removed <= OPEN_MAX_LINES},
        )

    @app.get("/snapshot/{ref}/diff", response_class=HTMLResponse)
    def snapshot_diff(request: Request, ref: str, path: str = "") -> HTMLResponse:
        if not history.valid_path(path):
            return not_found(request, "Unknown file.")
        try:
            sha = history.resolve_snapshot(repo, ref)
            diff = history.file_diff(repo, sha, path)
        except history.NotFound:
            return render(request, "_diff.html", status_code=404, diff=None)
        return render(request, "_diff.html", diff=diff)

    @app.get("/snapshot/{ref}/file", response_class=HTMLResponse)
    def snapshot_file(request: Request, ref: str, path: str = "") -> HTMLResponse:
        if not history.valid_path(path):
            return not_found(request, "Unknown file.")
        try:
            sha = history.resolve_snapshot(repo, ref)
            content, truncated = history.file_content(repo, sha, path)
        except history.NotFound:
            return not_found(request, f"{path} is not part of snapshot {ref}.")
        return render(
            request,
            "file.html",
            snapshot=history.get_snapshot(repo, sha),
            path=path,
            lines=content.splitlines(),
            truncated=truncated,
        )

    return app
