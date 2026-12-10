"""Tests of the impact check (v0.7). All content is synthetic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import LOVELACE, write
from homerewind import impact
from homerewind.cli import main
from homerewind.gitrepo import GitRepo
from homerewind.haapi import HAError
from homerewind.impact import EntityChange, ImpactNotifier, entity_changes, find_references
from homerewind.snapshot import take_snapshot
from homerewind.web.app import create_app
from test_restore import FakeClient

REGISTRY = ".storage/core.entity_registry"


def _registry(**entities: str) -> str:
    """Entity registry with registry id -> entity id."""
    items = [
        {"id": reg_id, "entity_id": entity_id, "original_name": f"Fake {reg_id}"}
        for reg_id, entity_id in entities.items()
    ]
    return json.dumps({"version": 1, "key": "core.entity_registry", "data": {"entities": items}})


AUTOMATIONS = """\
- id: "1"
  alias: Fake motion light
  triggers:
    - trigger: state
      entity_id: binary_sensor.fake_motion
  actions:
    - action: light.turn_on
      target:
        entity_id: light.fake_hall
- id: "2"
  alias: Fake template
  conditions:
    - condition: template
      value_template: "{{ states.sensor.fake_temp.state | float > 20 }}"
"""


@pytest.fixture
def repo(ha_config: Path, repo_dir: Path) -> GitRepo:
    write(ha_config, "automations.yaml", AUTOMATIONS)
    write(
        ha_config,
        REGISTRY,
        _registry(
            r1="binary_sensor.fake_motion",
            r2="light.fake_hall",
            r3="sensor.fake_temp",
            r4="switch.fake_unused",
        ),
    )
    take_snapshot(ha_config, repo_dir)
    return GitRepo(repo_dir)


def test_entity_changes_removed_and_renamed() -> None:
    before = _registry(r1="light.a", r2="light.b", r3="light.c")
    after = _registry(r1="light.a", r2="light.b_new")
    assert entity_changes(before, after) == [
        EntityChange("light.b", "Fake r2", "light.b_new"),
        EntityChange("light.c", "Fake r3"),
    ]
    assert entity_changes(before, before) == []
    assert entity_changes(before, None) == [
        EntityChange("light.a", "Fake r1"),
        EntityChange("light.b", "Fake r2"),
        EntityChange("light.c", "Fake r3"),
    ]
    assert entity_changes("not json", after) == []


def test_entity_id_taken_over_is_not_a_change() -> None:
    # A new registry entry got the old id (e.g. a re-added integration).
    assert entity_changes(_registry(r1="light.a"), _registry(r9="light.a")) == []


def test_references_match_whole_ids_only() -> None:
    files = {
        "notes.yaml": "light.a_2: x\nmy_light.a: y\nfoo: light.a\nbar: states.light.a.state\n",
    }
    refs = find_references(files, ["light.a"])
    assert [(r.path, r.lines) for r in refs["light.a"]] == [("notes.yaml", [3, 4])]
    assert find_references(files, []) == {}


def test_references_name_items() -> None:
    lovelace = {
        **LOVELACE,
        "data": {"config": {"views": [{"cards": [{"type": "tile", "entity": "light.fake_hall"}]}]}},
    }
    files = {"automations.yaml": AUTOMATIONS, ".storage/lovelace": json.dumps(lovelace)}
    refs = find_references(files, ["light.fake_hall", "sensor.fake_temp"])
    assert [r.where for r in refs["light.fake_hall"]] == [
        ".storage/lovelace: Default dashboard",
        "automations.yaml: Fake motion light",
    ]
    assert [r.where for r in refs["sensor.fake_temp"]] == ["automations.yaml: Fake template"]


def test_check_snapshot(ha_config: Path, repo: GitRepo) -> None:
    write(
        ha_config,
        REGISTRY,
        _registry(r1="binary_sensor.fake_motion", r2="light.fake_hallway"),
    )
    take_snapshot(ha_config, repo.path)
    report = impact.check(repo, repo.resolve("HEAD"))
    assert [(c.entity_id, c.new_entity_id) for c in report.changes] == [
        ("light.fake_hall", "light.fake_hallway"),
        ("sensor.fake_temp", None),
        ("switch.fake_unused", None),
    ]
    assert [i.change.entity_id for i in report.impacts] == ["light.fake_hall", "sensor.fake_temp"]
    assert len(report.renamed) == 1 and len(report.removed) == 2
    title, body = impact.message("abc1234", report)
    assert title == "HomeRewind: 2 entities are still in use"
    assert (
        "`light.fake_hall` (Fake r2) renamed to `light.fake_hallway`, "
        "used in automations.yaml: Fake motion light" in body
    )


def test_check_ignores_snapshots_without_registry_changes(ha_config: Path, repo: GitRepo) -> None:
    assert impact.check(repo, repo.resolve("HEAD")).changes == []  # first snapshot
    write(ha_config, "automations.yaml", "[]\n")
    take_snapshot(ha_config, repo.path)
    assert impact.check(repo, repo.resolve("HEAD")).changes == []


def test_reference_fixed_in_same_snapshot(ha_config: Path, repo: GitRepo) -> None:
    write(ha_config, REGISTRY, _registry(r1="binary_sensor.fake_motion", r2="light.fake_new"))
    write(ha_config, "automations.yaml", AUTOMATIONS.replace("light.fake_hall", "light.fake_new"))
    take_snapshot(ha_config, repo.path)
    report = impact.check(repo, repo.resolve("HEAD"))
    assert [i.change.entity_id for i in report.impacts] == ["sensor.fake_temp"]


def test_notifier(ha_config: Path, repo: GitRepo) -> None:
    client = FakeClient()
    notify = ImpactNotifier(repo, client)  # type: ignore[arg-type]
    notify(take_snapshot(ha_config, repo.path))  # nothing committed
    unused_gone = _registry(
        r1="binary_sensor.fake_motion", r2="light.fake_hall", r3="sensor.fake_temp"
    )
    write(ha_config, REGISTRY, unused_gone)
    notify(take_snapshot(ha_config, repo.path))  # only an unreferenced entity removed
    assert client.calls == []
    write(ha_config, REGISTRY, _registry(r1="binary_sensor.fake_motion", r2="light.fake_hall"))
    notify(take_snapshot(ha_config, repo.path))
    assert len(client.calls) == 1
    call, body = client.calls[0]
    assert call == "POST services/persistent_notification/create"
    assert body["title"] == "HomeRewind: 1 entity is still in use"
    assert body["notification_id"] == f"homerewind_impact_{repo.resolve('HEAD')[:7]}"


def test_notifier_survives_errors(
    ha_config: Path, repo: GitRepo, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeClient()

    def fail(path: str, body: Any) -> Any:
        raise HAError("Home Assistant not reachable: fake")

    client.post = fail  # type: ignore[method-assign]
    write(ha_config, REGISTRY, _registry())
    ImpactNotifier(repo, client)(take_snapshot(ha_config, repo.path))  # type: ignore[arg-type]
    assert "could not send the impact alert" in capsys.readouterr().err


def test_snapshot_page_shows_impact(ha_config: Path, repo: GitRepo) -> None:
    client = TestClient(create_app(repo.path))
    assert "Still in use" not in client.get(f"/snapshot/{repo.resolve('HEAD')}").text
    write(ha_config, REGISTRY, _registry(r1="binary_sensor.fake_motion", r2="light.fake_hallway"))
    take_snapshot(ha_config, repo.path)
    page = client.get(f"/snapshot/{repo.resolve('HEAD')}").text
    assert "Still in use" in page
    assert "renamed to <code>light.fake_hallway</code>" in page
    assert "Fake motion light" in page
    assert "3 entities removed or renamed, 1 not referenced" in page
    assert "<code>switch.fake_unused</code> (Fake r4) removed" in page


def test_cli_impact(ha_config: Path, repo: GitRepo, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--repo", str(repo.path), "impact"]) == 0
    assert "removed or renamed no entities" in capsys.readouterr().out
    write(ha_config, REGISTRY, _registry(r1="binary_sensor.fake_motion", r3="sensor.fake_temp"))
    take_snapshot(ha_config, repo.path)
    assert main(["--repo", str(repo.path), "impact"]) == 0
    out = capsys.readouterr().out
    assert "light.fake_hall (Fake r2) removed\n  still used in automations.yaml: Fake motion" in out
    assert "switch.fake_unused (Fake r4) removed\n" in out
