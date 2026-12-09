"""Tests of the read-only web UI, against a synthetic snapshot repository."""

from __future__ import annotations

import socket
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import write
from homerewind import history
from homerewind.gitrepo import GitRepo
from homerewind.snapshot import take_snapshot
from homerewind.web import app as web_app
from homerewind.web.app import PAGE_SIZE, create_app
from homerewind.web.server import UiServer

INGRESS = "/api/hassio_ingress/FakeToken_123"


@pytest.fixture
def repo(ha_config: Path, repo_dir: Path) -> Path:
    """Three snapshots: initial, an automation edit, a scene with HTML in it."""
    take_snapshot(ha_config, repo_dir)
    automations = (ha_config / "automations.yaml").read_text(encoding="utf-8")
    write(ha_config, "automations.yaml", automations.replace("fake_hallway", "fake_kitchen"))
    take_snapshot(ha_config, repo_dir)
    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: <script>alert(1)</script>\n")
    take_snapshot(ha_config, repo_dir)
    return repo_dir


@pytest.fixture
def client(repo: Path) -> TestClient:
    return TestClient(create_app(repo))


def _shas(repo: Path) -> list[str]:
    return [s.sha for s in history.list_snapshots(GitRepo(repo))]


def test_timeline_lists_snapshots_newest_first(client: TestClient, repo: Path) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert "3 snapshots" in page.text
    newest, middle, initial = _shas(repo)
    assert page.text.index(newest) < page.text.index(middle) < page.text.index(initial)
    assert ".storage/lovelace" in page.text
    assert "Load more" not in page.text


def test_empty_repository(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / "missing"))
    page = client.get("/")
    assert page.status_code == 200
    assert "No snapshots yet" in page.text
    assert client.get("/files").status_code == 200


def test_load_more_pages(ha_config: Path, repo_dir: Path) -> None:
    for i in range(PAGE_SIZE + 2):
        write(ha_config, "scenes.yaml", f"- id: fake_{i}\n  name: Fake {i}\n")
        take_snapshot(ha_config, repo_dir)
    client = TestClient(create_app(repo_dir))
    first = client.get("/")
    assert first.text.count('class="row"') == PAGE_SIZE
    assert f"snapshots?skip={PAGE_SIZE}" in first.text
    rest = client.get("/snapshots", params={"skip": PAGE_SIZE})
    assert rest.text.count('class="row"') == 2
    assert "Load more" not in rest.text
    assert "<html" not in rest.text  # a fragment for htmx, not a page


def test_snapshot_page_and_diff(client: TestClient, repo: Path) -> None:
    middle = _shas(repo)[1]
    page = client.get(f"/snapshot/{middle}")
    assert page.status_code == 200
    assert "automations.yaml" in page.text
    assert "+1" in page.text
    assert "&minus;1" in page.text
    # Small snapshots load their diff right away.
    assert 'hx-trigger="load"' in page.text

    diff = client.get(f"/snapshot/{middle[:7]}/diff", params={"path": "automations.yaml"})
    assert diff.status_code == 200
    assert '<tr class="del">' in diff.text
    assert "light.fake_hallway" in diff.text
    assert "light.fake_kitchen" in diff.text


def test_large_snapshots_load_diffs_on_demand(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(web_app, "OPEN_MAX_FILES", 4)
    initial = _shas(repo)[-1]
    page = client.get(f"/snapshot/{initial}")
    assert page.status_code == 200
    # Five files: more than OPEN_MAX_FILES, so every diff loads on demand.
    assert page.text.count("<details") == 5
    assert 'hx-trigger="load"' not in page.text
    assert "toggle once from:closest details" in page.text


def test_content_is_escaped(client: TestClient, repo: Path) -> None:
    newest = _shas(repo)[0]
    diff = client.get(f"/snapshot/{newest}/diff", params={"path": "scenes.yaml"})
    assert "<script>alert" not in diff.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in diff.text
    page = client.get(f"/snapshot/{newest}/file", params={"path": "scenes.yaml"})
    assert "<script>alert" not in page.text


def test_search_by_content(client: TestClient, repo: Path) -> None:
    newest, middle, initial = _shas(repo)
    page = client.get("/", params={"q": "light.fake_kitchen"})
    assert middle in page.text
    assert newest not in page.text
    assert initial not in page.text
    nothing = client.get("/", params={"q": "light.does_not_exist"})
    assert "Nothing found." in nothing.text


def test_search_by_file_name(client: TestClient, repo: Path) -> None:
    newest, middle, initial = _shas(repo)
    page = client.get("/", params={"q": "SCENES", "mode": "file"})
    assert newest in page.text
    assert initial in page.text
    assert middle not in page.text


def test_file_history_and_files(client: TestClient, repo: Path) -> None:
    newest, middle, initial = _shas(repo)
    page = client.get("/history", params={"path": "automations.yaml"})
    assert page.status_code == 200
    assert middle in page.text
    assert initial in page.text
    assert newest not in page.text
    files = client.get("/files")
    assert "history?path=.storage/lovelace" in files.text


def test_view_file_at_snapshot(client: TestClient, repo: Path) -> None:
    initial = _shas(repo)[-1]
    page = client.get(f"/snapshot/{initial}/file", params={"path": "automations.yaml"})
    assert page.status_code == 200
    assert "light.fake_hallway" in page.text
    assert "light.fake_kitchen" not in page.text


@pytest.mark.parametrize(
    "url",
    [
        "/snapshot/0000000",
        "/snapshot/HEAD",
        "/snapshot/--output=x",
        "/snapshot/HEAD~1/diff?path=automations.yaml",
        "/history?path=../etc/passwd",
        "/history?path=/etc/passwd",
        "/history?path=-p",
        "/history?path=never_existed.yaml",
        "/snapshots?path=../x",
    ],
)
def test_bad_input_is_not_found(client: TestClient, url: str) -> None:
    assert client.get(url).status_code == 404


def test_file_outside_snapshot_is_not_found(client: TestClient, repo: Path) -> None:
    initial = _shas(repo)[-1]
    page = client.get(f"/snapshot/{initial}/file", params={"path": "secrets.yaml"})
    assert page.status_code == 404
    diff = client.get(f"/snapshot/{initial}/diff", params={"path": "nope.yaml"})
    assert diff.status_code == 404


def test_valid_path() -> None:
    assert history.valid_path(".storage/lovelace.dashboard_fake")
    for bad in ("", "/abs", "../up", "a/../b", "a//b", "-x", ":(glob)*", "a\\b", "a\x00b"):
        assert not history.valid_path(bad), bad


def test_base_href_follows_ingress_path(client: TestClient) -> None:
    page = client.get("/", headers={"X-Ingress-Path": INGRESS})
    assert f'<base href="{INGRESS}/">' in page.text
    # Anything that does not look like an ingress path is ignored.
    page = client.get("/", headers={"X-Ingress-Path": '/x"><script>'})
    assert '<base href="/">' in page.text


def test_links_are_relative(client: TestClient, repo: Path) -> None:
    for url in ("/", "/files", f"/snapshot/{_shas(repo)[1]}"):
        text = client.get(url).text.replace('<base href="/">', "")
        assert 'href="/' not in text
        assert 'src="/' not in text
        assert 'hx-get="/' not in text


def test_only_allowed_clients(repo: Path) -> None:
    denied = TestClient(create_app(repo, allowed_clients={"172.30.32.2"}))
    assert denied.get("/").status_code == 403
    assert denied.get("/static/htmx.min.js").status_code == 403
    allowed = TestClient(create_app(repo, allowed_clients={"testclient"}))
    assert allowed.get("/").status_code == 200


def test_security_headers_and_static_files(client: TestClient) -> None:
    page = client.get("/")
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert client.get("/static/htmx.min.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/docs").status_code == 404


def test_parse_diff_line_numbers() -> None:
    patch = (
        "diff --git a/f b/f\n--- a/f\n+++ b/f\n"
        "@@ -3,3 +3,3 @@ head\n keep\n-old\n+new\n keep2\n\\ No newline at end of file\n"
    )
    diff = history.parse_diff("f", patch)
    kinds = [(line.kind, line.old, line.new) for line in diff.lines]
    assert kinds == [
        ("hunk", None, None),
        ("ctx", 3, 3),
        ("del", 4, None),
        ("add", None, 4),
        ("ctx", 5, 5),
        ("meta", None, None),
    ]
    assert (diff.added, diff.removed) == (1, 1)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_ui_server_serves_and_stops(repo: Path) -> None:
    port = _free_port()
    server = UiServer(repo, "127.0.0.1", port)
    assert server.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert resp.status == 200
            assert "HomeRewind" in resp.read().decode()
    finally:
        server.stop()
    assert not server.running


def test_ui_server_reports_busy_port(repo: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = UiServer(repo, "127.0.0.1", sock.getsockname()[1])
        assert not server.start(timeout=5)
        server.stop()
