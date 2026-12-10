"""Web UI, served through Home Assistant ingress.

Every link in the templates is relative to a ``<base href>`` built from the
``X-Ingress-Path`` header, so the UI works under the per-install ingress path.

Browsing is read-only. If rollback is enabled (a Home Assistant API client and
a snapshot service are given), single items can be restored after a preview
and an explicit confirmation.
"""

from __future__ import annotations

import hmac
import re
import secrets
import urllib.parse
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from homerewind import __version__, history, impact, restore
from homerewind.gitrepo import GitError, GitRepo
from homerewind.haapi import HAClient, HAError
from homerewind.service import SnapshotService
from homerewind.snapshot import Attribution, SnapshotAborted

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


def _same_origin(request: Request) -> bool:
    """Browsers mark cross-site form posts; those are refused outright."""
    return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")


async def _read_form(request: Request) -> dict[str, str]:
    """A small url-encoded form (no python-multipart needed)."""
    body = (await request.body())[:8192].decode("utf-8", "replace")
    return {k: v[0] for k, v in urllib.parse.parse_qs(body, keep_blank_values=True).items()}


def _ingress_user(request: Request) -> tuple[str, str]:
    """(display name, user id) of the Home Assistant user, from ingress headers.

    The Supervisor sets these headers on ingress requests; only requests from
    the ingress gateway are accepted, so they cannot be forged by a browser.
    """
    user_id = request.headers.get("x-remote-user-id", "").strip()
    name = (
        request.headers.get("x-remote-user-display-name", "").strip()
        or request.headers.get("x-remote-user-name", "").strip()
        or "Unknown user"
    )
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", user_id):
        user_id = "unknown"
    return name[:100], user_id


def create_app(
    repo_path: Path,
    allowed_clients: Iterable[str] | None = None,
    *,
    source: Path | None = None,
    service: SnapshotService | None = None,
    client: HAClient | None = None,
) -> FastAPI:
    """Build the UI app. ``allowed_clients``: client IPs to accept (None = any).

    Rollback is offered only if ``source``, ``service`` and ``client`` are set.
    """
    repo = GitRepo(repo_path)
    templates = _templates()
    allowed = set(allowed_clients) if allowed_clients is not None else None
    templates.env.globals["rollback"] = False
    templates.env.globals["restorable"] = lambda path: restore.file_kind(path) is not None
    token_secret = secrets.token_bytes(32)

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
            "notes": history.notes(repo, [snap.sha for snap in snapshots[:PAGE_SIZE]]),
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
            note=history.notes(repo, [sha]).get(sha, ""),
            max_note=history.MAX_NOTE_CHARS,
            impact=impact.check(repo, sha),
        )

    @app.post("/snapshot/{ref}/note")
    async def snapshot_note(request: Request, ref: str) -> Response:
        if not _same_origin(request):
            return PlainTextResponse("Forbidden", status_code=403)
        try:
            sha = history.resolve_snapshot(repo, ref)
        except history.NotFound:
            return not_found(request, f"Snapshot {ref} does not exist.")
        form = await _read_form(request)
        await run_in_threadpool(history.set_note, repo, sha, form.get("note", ""))
        return RedirectResponse(f"{_base_href(request)}snapshot/{sha}", status_code=303)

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

    if source is not None and service is not None and client is not None:
        templates.env.globals["rollback"] = True
        _add_restore_routes(app, repo, source, service, client, token_secret, render, not_found)
    return app


def _add_restore_routes(
    app: FastAPI,
    repo: GitRepo,
    source: Path,
    service: SnapshotService,
    client: HAClient,
    token_secret: bytes,
    render: Callable[..., HTMLResponse],
    not_found: Callable[[Request, str], HTMLResponse],
) -> None:
    def load(ref: str, path: str) -> tuple[str, list[restore.ItemStatus]]:
        """Resolve the snapshot and compare its items with the live config."""
        if not history.valid_path(path) or restore.file_kind(path) is None:
            raise history.NotFound(path)
        sha = history.resolve_snapshot(repo, ref)
        old_text = history.file_content(repo, sha, path, limit=None)[0]
        old_items = restore.parse_items(path, old_text)
        current_items = restore.parse_items(path, restore.read_current(source, path))
        return sha, restore.compare(old_items, current_items)

    def failed(request: Request, message: str, status_code: int = 400) -> HTMLResponse:
        return render(request, "restore_failed.html", status_code=status_code, message=message)

    @app.get("/restore", response_class=HTMLResponse)
    def restore_list(request: Request, ref: str = "", path: str = "") -> HTMLResponse:
        try:
            sha, statuses = load(ref, path)
        except history.NotFound:
            return not_found(request, f"{path} is not part of snapshot {ref}.")
        except restore.RestoreError as err:
            return failed(request, str(err))
        return render(
            request,
            "restore.html",
            snapshot=history.get_snapshot(repo, sha),
            path=path,
            kind=restore.file_kind(path),
            statuses=statuses,
        )

    @app.get("/restore/item", response_class=HTMLResponse)
    def restore_preview(
        request: Request, ref: str = "", path: str = "", item: str = ""
    ) -> HTMLResponse:
        try:
            sha, statuses = load(ref, path)
        except history.NotFound:
            return not_found(request, f"{path} is not part of snapshot {ref}.")
        except restore.RestoreError as err:
            return failed(request, str(err))
        status = next((s for s in statuses if s.item.id == item), None)
        if status is None:
            return not_found(request, f"{path} in snapshot {ref} has no such item.")
        return render(
            request,
            "restore_item.html",
            snapshot=history.get_snapshot(repo, sha),
            path=path,
            kind=restore.file_kind(path),
            status=status,
            diff=restore.item_diff(status, path),
            token=restore.confirm_token(token_secret, sha, path, status),
        )

    @app.post("/restore", response_class=HTMLResponse)
    async def restore_run(request: Request) -> HTMLResponse:
        if not _same_origin(request):
            return failed(request, "Request refused.", status_code=403)
        form = await _read_form(request)
        ref, path, item = form.get("ref", ""), form.get("path", ""), form.get("item", "")
        token = form.get("token", "")
        name, user_id = _ingress_user(request)
        return await run_in_threadpool(_restore, request, ref, path, item, token, name, user_id)

    def _restore(
        request: Request, ref: str, path: str, item: str, token: str, name: str, user_id: str
    ) -> HTMLResponse:
        review = "restore/item?" + urllib.parse.urlencode({"ref": ref, "path": path, "item": item})
        # 1. Record the current state first, so the restore can be undone.
        try:
            service.snapshot()
        except (SnapshotAborted, GitError) as err:
            return failed(request, f"No snapshot could be taken before the restore ({err}).", 500)
        # 2. The item must still be exactly as it was in the preview.
        try:
            sha, statuses = load(ref, path)
        except history.NotFound:
            return not_found(request, f"{path} is not part of snapshot {ref}.")
        except restore.RestoreError as err:
            return failed(request, str(err))
        status = next((s for s in statuses if s.item.id == item), None)
        if status is None:
            return not_found(request, f"{path} in snapshot {ref} has no such item.")
        expected = restore.confirm_token(token_secret, sha, path, status)
        if not token or not hmac.compare_digest(token, expected):
            return render(
                request,
                "restore_failed.html",
                status_code=409,
                message="This item changed since you reviewed it. Nothing was restored.",
                review=review,
            )
        if status.state == "same":
            return failed(request, "This item is already the same as in the snapshot.")
        # 3. Hand it to Home Assistant.
        try:
            restore.restore_item(client, source, path, status)
        except (restore.RestoreError, HAError) as err:
            return render(
                request,
                "restore_failed.html",
                status_code=502,
                message=f"Home Assistant did not accept the restore: {err}",
                review=review,
            )
        snapshot = history.get_snapshot(repo, sha)
        kind = restore.file_kind(path)
        noun = kind.noun if kind else "item"
        service.expect(
            path,
            Attribution(
                name=name,
                email=f"{user_id}@homeassistant.local",
                subject=f"Restore {noun} '{status.item.name}' from snapshot {snapshot.short}",
                details=f"Restored by {name} through HomeRewind.",
            ),
        )
        print(
            f"Restored {noun} '{status.item.name}' ({path}) from snapshot {snapshot.short}"
            f" for {name}",
            flush=True,
        )
        return render(
            request,
            "restore_done.html",
            snapshot=snapshot,
            path=path,
            noun=noun,
            status=status,
        )
