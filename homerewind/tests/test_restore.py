"""Tests of item parsing and restore requests. All content is synthetic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import AUTOMATIONS, INPUT_BOOLEAN, LOVELACE, SCRIPTS, write
from homerewind import restore
from homerewind.restore import ItemStatus, RestoreError, file_kind, parse_items


class FakeClient:
    """Records what would be sent to Home Assistant."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def post(self, path: str, body: Any) -> Any:
        self.calls.append((f"POST {path}", body))
        return {"result": "ok"}

    def ws_command(self, command: dict[str, Any]) -> Any:
        self.calls.append(("WS", command))
        return None


def _status(path: str, old: str, current: str | None, item_id: str) -> ItemStatus:
    old_items = parse_items(path, old)
    current_items = parse_items(path, current)
    return next(s for s in restore.compare(old_items, current_items) if s.item.id == item_id)


def test_file_kinds() -> None:
    assert file_kind("automations.yaml").domain == "automation"
    assert file_kind("scripts.yaml").kind == "script"
    assert file_kind("scenes.yaml").kind == "scene"
    assert file_kind(".storage/input_boolean").domain == "input_boolean"
    assert file_kind(".storage/schedule").kind == "helper"
    assert file_kind(".storage/lovelace").kind == "dashboard"
    assert file_kind(".storage/lovelace.dashboard_fake").kind == "dashboard"
    for path in (
        ".storage/lovelace_dashboards",
        ".storage/lovelace_resources",
        "secrets.yaml",
        ".storage/auth",
        "configuration.yaml",
        "../automations.yaml",
    ):
        assert file_kind(path) is None, path


def test_parse_automations_and_scenes() -> None:
    items = parse_items("automations.yaml", AUTOMATIONS)
    assert list(items) == ["1700000000001"]
    assert items["1700000000001"].name == "Fake hallway light"
    scenes = parse_items("scenes.yaml", "- id: fake_scene\n  name: Fake scene\n  entities: {}\n")
    assert scenes["fake_scene"].name == "Fake scene"
    # Items without an id cannot be edited through the API and are not listed.
    assert parse_items("automations.yaml", "- alias: No id\n") == {}
    assert parse_items("automations.yaml", "") == {}
    assert parse_items("automations.yaml", None) == {}


def test_parse_scripts_keeps_tags() -> None:
    items = parse_items("scripts.yaml", SCRIPTS)
    item = items["fake_script"]
    assert item.name == "Fake script"
    assert item.tagged
    assert "message: !include 'fake_message.yaml'" in item.text
    status = ItemStatus(item, None)
    assert "YAML tag" in (status.blocker or "")


def test_parse_helpers_and_dashboards() -> None:
    helpers = parse_items(".storage/input_boolean", json.dumps(INPUT_BOOLEAN))
    assert helpers["fake_guest_mode"].name == "Fake guest mode"
    dashboards = parse_items(".storage/lovelace", json.dumps(LOVELACE))
    assert dashboards["dashboard"].name == "Default dashboard"
    assert dashboards["dashboard"].config == LOVELACE["data"]["config"]


def test_parse_errors() -> None:
    with pytest.raises(RestoreError):
        parse_items("automations.yaml", "- id: [unclosed\n")
    with pytest.raises(RestoreError):
        parse_items(".storage/input_boolean", "{not json")
    with pytest.raises(RestoreError):
        parse_items("secrets.yaml", "fake: x\n")


def test_compare_states_and_diff() -> None:
    old = (
        "- id: a\n  alias: Fake A\n  mode: single\n- id: b\n  alias: Fake B\n- id: c\n  alias: C\n"
    )
    now = "- id: a\n  alias: Fake A\n  mode: restart\n- id: c\n  alias: C\n- id: d\n  alias: D\n"
    statuses = restore.compare(
        parse_items("automations.yaml", old), parse_items("automations.yaml", now)
    )
    assert [(s.item.id, s.state) for s in statuses] == [
        ("a", "changed"),
        ("b", "deleted"),
        ("c", "same"),
    ]
    diff = restore.item_diff(statuses[0], "automations.yaml")
    assert diff.added == 1
    assert diff.removed == 1
    assert [line.text for line in diff.lines if line.kind == "add"] == ["mode: single"]
    created = restore.item_diff(statuses[1], "automations.yaml")
    assert created.removed == 0
    assert created.added == 2


def test_credentials_are_never_restored() -> None:
    old = "- id: a\n  alias: Fake\n  fake_api_key: not-a-real-key\n"
    status = _status("automations.yaml", old, None, "a")
    assert "credential" in (status.blocker or "")
    with pytest.raises(RestoreError, match="credential"):
        restore.restore_item(FakeClient(), Path("/nonexistent"), "automations.yaml", status)  # type: ignore[arg-type]


def test_confirm_token_binds_current_version() -> None:
    old = "- id: a\n  alias: Fake\n  mode: single\n"
    first = _status("automations.yaml", old, "- id: a\n  alias: Fake\n", "a")
    second = _status("automations.yaml", old, "- id: a\n  alias: Fake 2\n", "a")
    secret = b"fake-secret"
    token = restore.confirm_token(secret, "abc", "automations.yaml", first)
    assert token == restore.confirm_token(secret, "abc", "automations.yaml", first)
    assert token != restore.confirm_token(secret, "abc", "automations.yaml", second)
    assert token != restore.confirm_token(b"other", "abc", "automations.yaml", first)
    assert token != restore.confirm_token(secret, "abd", "automations.yaml", first)


@pytest.mark.parametrize(
    ("path", "old", "item_id", "expected"),
    [
        (
            "automations.yaml",
            "- id: '17/0'\n  alias: Fake\n  triggers: []\n",
            "17/0",
            (
                "POST config/automation/config/17%2F0",
                {"id": "17/0", "alias": "Fake", "triggers": []},
            ),
        ),
        (
            "scripts.yaml",
            "fake_script:\n  alias: Fake\n  sequence: []\n",
            "fake_script",
            ("POST config/script/config/fake_script", {"alias": "Fake", "sequence": []}),
        ),
        (
            "scenes.yaml",
            "- id: fake_scene\n  name: Fake\n  entities: {}\n",
            "fake_scene",
            (
                "POST config/scene/config/fake_scene",
                {"id": "fake_scene", "name": "Fake", "entities": {}},
            ),
        ),
    ],
)
def test_restore_yaml_items(
    path: str, old: str, item_id: str, expected: tuple[str, Any], tmp_path: Path
) -> None:
    client = FakeClient()
    restore.restore_item(client, tmp_path, path, _status(path, old, None, item_id))  # type: ignore[arg-type]
    assert client.calls == [expected]


def _helpers(*items: dict[str, Any]) -> str:
    return json.dumps({**INPUT_BOOLEAN, "data": {"items": list(items)}})


def test_restore_helper_updates_or_creates(tmp_path: Path) -> None:
    old = _helpers({"id": "fake_guest_mode", "name": "Fake guest mode", "icon": "mdi:fake"})
    now = _helpers({"id": "fake_guest_mode", "name": "Renamed"})
    client = FakeClient()
    path = ".storage/input_boolean"
    restore.restore_item(client, tmp_path, path, _status(path, old, now, "fake_guest_mode"))  # type: ignore[arg-type]
    restore.restore_item(client, tmp_path, path, _status(path, old, _helpers(), "fake_guest_mode"))  # type: ignore[arg-type]
    assert client.calls == [
        (
            "WS",
            {
                "type": "input_boolean/update",
                "input_boolean_id": "fake_guest_mode",
                "name": "Fake guest mode",
                "icon": "mdi:fake",
            },
        ),
        ("WS", {"type": "input_boolean/create", "name": "Fake guest mode", "icon": "mdi:fake"}),
    ]


def test_restore_dashboards(tmp_path: Path) -> None:
    old = json.dumps(LOVELACE)
    client = FakeClient()
    status = _status(".storage/lovelace", old, None, "dashboard")
    restore.restore_item(client, tmp_path, ".storage/lovelace", status)  # type: ignore[arg-type]

    path = ".storage/lovelace.dashboard_fake"
    status = _status(path, old, None, "dashboard")
    with pytest.raises(RestoreError, match="no longer exists"):
        restore.restore_item(client, tmp_path, path, status)  # type: ignore[arg-type]
    dashboards = {"data": {"items": [{"id": "dashboard_fake", "url_path": "fake-dash"}]}}
    write(tmp_path, ".storage/lovelace_dashboards", json.dumps(dashboards))
    restore.restore_item(client, tmp_path, path, status)  # type: ignore[arg-type]

    config = LOVELACE["data"]["config"]
    assert client.calls == [
        ("WS", {"type": "lovelace/config/save", "url_path": None, "config": config}),
        ("WS", {"type": "lovelace/config/save", "url_path": "fake-dash", "config": config}),
    ]


def test_read_current_ignores_symlinks(tmp_path: Path) -> None:
    write(tmp_path, "real.yaml", "- id: a\n")
    (tmp_path / "automations.yaml").symlink_to(tmp_path / "real.yaml")
    assert restore.read_current(tmp_path, "automations.yaml") is None
    assert restore.read_current(tmp_path, "scenes.yaml") is None
