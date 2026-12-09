"""Tests of rollback in the web UI, with a fake Home Assistant. All content is synthetic."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import AUTOMATIONS, write
from homerewind import history
from homerewind.gitrepo import GitRepo
from homerewind.haapi import HAError
from homerewind.service import SnapshotService
from homerewind.web.app import create_app
from test_restore import FakeClient

USER = {
    "X-Remote-User-Id": "0123456789abcdef",
    "X-Remote-User-Name": "fakeuser",
    "X-Remote-User-Display-Name": "Fake User",
}


class Env:
    def __init__(self, ha_config: Path, repo_dir: Path) -> None:
        self.source = ha_config
        self.repo = repo_dir
        self.service = SnapshotService(ha_config, repo_dir)
        self.ha = FakeClient()
        self.client = TestClient(
            create_app(repo_dir, source=ha_config, service=self.service, client=self.ha)  # type: ignore[arg-type]
        )

    def shas(self) -> list[str]:
        return [s.sha for s in history.list_snapshots(GitRepo(self.repo))]

    def preview(self, sha: str, item: str = "1700000000001") -> Any:
        page = self.client.get(
            "/restore/item", params={"ref": sha, "path": "automations.yaml", "item": item}
        )
        assert page.status_code == 200
        return page

    def form(self, page: Any) -> dict[str, str]:
        return dict(re.findall(r'name="(\w+)" value="([^"]*)"', page.text))


@pytest.fixture
def env(ha_config: Path, repo_dir: Path) -> Env:
    """Two snapshots: the original automation, then an edited one."""
    env = Env(ha_config, repo_dir)
    env.service.snapshot()
    write(ha_config, "automations.yaml", AUTOMATIONS.replace("fake_hallway", "fake_kitchen"))
    env.service.snapshot()
    return env


def test_read_only_without_client(ha_config: Path, repo_dir: Path) -> None:
    SnapshotService(ha_config, repo_dir).snapshot()
    client = TestClient(create_app(repo_dir))
    sha = history.list_snapshots(GitRepo(repo_dir))[0].sha
    assert "restore" not in client.get(f"/snapshot/{sha}").text
    assert "read-only" in client.get("/").text
    assert (
        client.get("/restore", params={"ref": sha, "path": "automations.yaml"}).status_code == 404
    )
    assert client.post("/restore", data={"ref": sha}).status_code in (404, 405)


def test_restore_links_and_item_list(env: Env) -> None:
    _, first = env.shas()
    page = env.client.get(f"/snapshot/{first}")
    assert f"restore?ref={first}&amp;path=automations.yaml" in page.text
    assert "restore?ref" in page.text
    listing = env.client.get("/restore", params={"ref": first, "path": "automations.yaml"})
    assert listing.status_code == 200
    assert "Fake hallway light" in listing.text
    assert "changed since" in listing.text
    scripts = env.client.get("/restore", params={"ref": first, "path": "scripts.yaml"})
    assert "YAML tag" in scripts.text
    bad = env.client.get("/restore", params={"ref": first, "path": "configuration.yaml"})
    assert bad.status_code == 404


def test_preview_shows_diff_and_form(env: Env) -> None:
    _, first = env.shas()
    page = env.preview(first)
    assert "light.fake_kitchen" in page.text
    assert "light.fake_hallway" in page.text
    form = env.form(page)
    assert form["ref"] == first
    assert form["item"] == "1700000000001"
    assert len(form["token"]) == 64
    assert env.ha.calls == []


def test_restore_flow_snapshots_first_and_credits_user(env: Env) -> None:
    _, first = env.shas()
    form = env.form(env.preview(first))
    # A change that was not snapshotted yet must be recorded before restoring.
    write(env.source, "scenes.yaml", "- id: fake_new\n  name: Fake new\n")
    done = env.client.post("/restore", data=form, headers=USER)
    assert done.status_code == 200, done.text
    assert "Restored automation" in done.text
    assert len(env.shas()) == 3  # the pre-restore snapshot
    assert len(env.ha.calls) == 1
    call, body = env.ha.calls[0]
    assert call == "POST config/automation/config/1700000000001"
    assert body["actions"][0]["target"]["entity_id"] == "light.fake_hallway"

    # Home Assistant writes the file; the next snapshot is credited to the user.
    write(env.source, "automations.yaml", AUTOMATIONS)
    result = env.service.snapshot()
    assert result.attribution is not None
    latest = history.list_snapshots(GitRepo(env.repo))[0]
    assert latest.author == "Fake User"
    assert latest.subject.startswith("Restore automation 'Fake hallway light' from snapshot")
    email = GitRepo(env.repo).run("log", "-1", "--format=%ae").stdout.strip()
    assert email == "0123456789abcdef@homeassistant.local"
    timeline = env.client.get("/")
    assert "Fake User" in timeline.text

    # Later snapshots are automatic again.
    write(env.source, "scenes.yaml", "[]\n")
    assert env.service.snapshot().attribution is None


def test_restore_refused_if_item_changed_since_preview(env: Env) -> None:
    _, first = env.shas()
    form = env.form(env.preview(first))
    write(env.source, "automations.yaml", AUTOMATIONS.replace("fake_hallway", "fake_garage"))
    page = env.client.post("/restore", data=form, headers=USER)
    assert page.status_code == 409
    assert "changed since you reviewed it" in page.text
    assert "Review again" in page.text
    assert env.ha.calls == []


@pytest.mark.parametrize("field", ["token", "item", "ref", "path"])
def test_restore_refused_on_tampered_form(env: Env, field: str) -> None:
    _, first = env.shas()
    form = env.form(env.preview(first))
    form[field] = "0" * 8 if field != "path" else "scenes.yaml"
    assert env.client.post("/restore", data=form).status_code in (404, 409)
    assert env.ha.calls == []


def test_restore_refused_cross_site(env: Env) -> None:
    _, first = env.shas()
    form = env.form(env.preview(first))
    page = env.client.post("/restore", data=form, headers={"Sec-Fetch-Site": "cross-site"})
    assert page.status_code == 403
    assert env.ha.calls == []


def test_restore_reports_home_assistant_errors(env: Env) -> None:
    _, first = env.shas()
    form = env.form(env.preview(first))

    def fail(path: str, body: Any) -> Any:
        raise HAError("HTTP 400: Message malformed: fake")

    env.ha.post = fail  # type: ignore[method-assign]
    page = env.client.post("/restore", data=form)
    assert page.status_code == 502
    assert "Message malformed: fake" in page.text
    write(env.source, "automations.yaml", AUTOMATIONS)
    assert env.service.snapshot().attribution is None


def test_restore_of_unchanged_item_is_refused(env: Env) -> None:
    latest, _ = env.shas()
    page = env.preview(latest)
    assert "Nothing to restore" in page.text
    assert 'name="token"' not in page.text
