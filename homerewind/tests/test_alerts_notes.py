"""Tests of deletion alerts and snapshot notes (v0.6). All content is synthetic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import INPUT_BOOLEAN, write
from homerewind import history
from homerewind.alerts import Alerter, deleted_items, message
from homerewind.gitrepo import GitRepo
from homerewind.haapi import HAError
from homerewind.snapshot import Attribution, take_snapshot
from homerewind.web.app import create_app
from test_restore import FakeClient


def _automations(*ids: str) -> str:
    return "".join(f"- id: '{i}'\n  alias: Fake {i}\n" for i in ids) or "[]\n"


def _helpers(*ids: str) -> str:
    items = [{"id": i, "name": f"Fake {i}"} for i in ids]
    return json.dumps({**INPUT_BOOLEAN, "data": {"items": items}})


@pytest.fixture
def repo(ha_config: Path, repo_dir: Path) -> GitRepo:
    write(ha_config, "automations.yaml", _automations("a", "b", "c", "d"))
    write(ha_config, ".storage/input_boolean", _helpers("x", "y"))
    take_snapshot(ha_config, repo_dir)
    return GitRepo(repo_dir)


def test_first_snapshot_deletes_nothing(repo: GitRepo) -> None:
    assert deleted_items(repo, repo.resolve("HEAD")) == []


def test_deleted_items_per_file(ha_config: Path, repo: GitRepo) -> None:
    write(ha_config, "automations.yaml", _automations("b", "e"))
    write(ha_config, ".storage/input_boolean", _helpers())
    take_snapshot(ha_config, repo.path)
    deleted = {d.path: (d.noun, d.names) for d in deleted_items(repo, repo.resolve("HEAD"))}
    assert deleted == {
        "automations.yaml": ("automation", ["Fake a", "Fake c", "Fake d"]),
        ".storage/input_boolean": ("helper", ["Fake x", "Fake y"]),
    }
    title, body = message("abc1234", deleted_items(repo, repo.resolve("HEAD")))
    assert title == "HomeRewind: 5 items deleted"
    assert "3 automation(s) from `automations.yaml`: Fake a, Fake c, Fake d" in body


def test_deleted_file_counts_its_items(ha_config: Path, repo: GitRepo) -> None:
    (ha_config / ".storage/input_boolean").unlink()
    take_snapshot(ha_config, repo.path)
    deleted = deleted_items(repo, repo.resolve("HEAD"))
    assert [(d.path, d.names) for d in deleted] == [
        (".storage/input_boolean", ["Fake x", "Fake y"])
    ]


def test_message_lists_at_most_ten_names() -> None:
    from homerewind.alerts import Deleted

    _, body = message("abc1234", [Deleted("automations.yaml", "automation", list("abcdefghijkl"))])
    assert "a, b, c, d, e, f, g, h, i, j and 2 more" in body


def test_alerter_notifies_at_threshold(ha_config: Path, repo: GitRepo) -> None:
    client = FakeClient()
    alert = Alerter(repo, client, threshold=3)  # type: ignore[arg-type]
    write(ha_config, "automations.yaml", _automations("a", "b", "c"))
    alert(take_snapshot(ha_config, repo.path))  # 1 deleted: below threshold
    assert client.calls == []
    write(ha_config, "automations.yaml", _automations())
    result = take_snapshot(ha_config, repo.path)
    alert(result)
    assert len(client.calls) == 1
    call, body = client.calls[0]
    assert call == "POST services/persistent_notification/create"
    assert body["title"] == "HomeRewind: 3 items deleted"
    assert body["notification_id"] == f"homerewind_{repo.resolve('HEAD')[:7]}"


def test_alerter_skips_restores_and_quiet_snapshots(ha_config: Path, repo: GitRepo) -> None:
    client = FakeClient()
    alert = Alerter(repo, client, threshold=1)  # type: ignore[arg-type]
    alert(take_snapshot(ha_config, repo.path))  # nothing changed, nothing committed
    restore_attr = Attribution("Fake User", "fake@example.invalid", "Restore x")
    write(ha_config, "automations.yaml", _automations())
    alert(take_snapshot(ha_config, repo.path, attribute=lambda _paths: restore_attr))
    assert client.calls == []
    Alerter(repo, client, threshold=0)(take_snapshot(ha_config, repo.path))  # type: ignore[arg-type]
    assert client.calls == []


def test_alerter_survives_home_assistant_errors(
    ha_config: Path, repo: GitRepo, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeClient()

    def fail(path: str, body: Any) -> Any:
        raise HAError("Home Assistant not reachable: fake")

    client.post = fail  # type: ignore[method-assign]
    write(ha_config, "automations.yaml", _automations())
    Alerter(repo, client, threshold=1)(take_snapshot(ha_config, repo.path))  # type: ignore[arg-type]
    assert "could not send the deletion alert" in capsys.readouterr().err


# --- notes ------------------------------------------------------------------------


def test_notes_roundtrip(repo: GitRepo) -> None:
    sha = repo.resolve("HEAD")
    assert history.notes(repo, [sha]) == {}
    history.set_note(repo, sha, "  before the fake heating rework \x07\r\nline 2 ")
    assert history.notes(repo, [sha]) == {sha: "before the fake heating rework\nline 2"}
    history.set_note(repo, sha, "x" * 900)
    assert len(history.notes(repo, [sha])[sha]) == history.MAX_NOTE_CHARS
    history.set_note(repo, sha, "   ")
    assert history.notes(repo, [sha]) == {}
    history.set_note(repo, sha, "")  # removing a missing note is fine


def test_notes_do_not_touch_the_work_tree(ha_config: Path, repo: GitRepo) -> None:
    history.set_note(repo, repo.resolve("HEAD"), "fake note")
    assert repo.run("status", "--porcelain").stdout == ""
    assert history.count_snapshots(repo) == 1
    write(ha_config, "automations.yaml", _automations("a"))
    assert take_snapshot(ha_config, repo.path).committed


def test_note_in_web_ui(repo: GitRepo) -> None:
    sha = repo.resolve("HEAD")
    client = TestClient(create_app(repo.path))
    page = client.get(f"/snapshot/{sha}")
    assert f'action="snapshot/{sha}/note"' in page.text
    saved = client.post(
        f"/snapshot/{sha[:7]}/note",
        data={"note": "<b>Fake</b> note"},
        headers={"X-Ingress-Path": "/api/hassio_ingress/FakeToken_123"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert saved.headers["location"] == f"/api/hassio_ingress/FakeToken_123/snapshot/{sha}"
    timeline = client.get("/")
    assert "&lt;b&gt;Fake&lt;/b&gt; note" in timeline.text
    assert 'value="&lt;b&gt;Fake&lt;/b&gt; note"' in client.get(f"/snapshot/{sha}").text
    refused = client.post(
        f"/snapshot/{sha}/note", data={"note": "x"}, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert refused.status_code == 403
    assert client.post("/snapshot/0000000/note", data={"note": "x"}).status_code == 404
    assert history.notes(repo, [sha]) == {sha: "<b>Fake</b> note"}
