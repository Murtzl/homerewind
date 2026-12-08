"""Shared fixtures. All config content here is synthetic."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

AUTOMATIONS = """\
- id: "1700000000001"
  alias: Fake hallway light
  triggers:
    - trigger: state
      entity_id: binary_sensor.fake_motion
      to: "on"
  actions:
    - action: light.turn_on
      target:
        entity_id: light.fake_hallway
"""

SCRIPTS = """\
fake_script:
  alias: Fake script
  sequence:
    - action: notify.fake
      data:
        message: !include fake_message.yaml
"""

LOVELACE = {
    "version": 1,
    "minor_version": 1,
    "key": "lovelace",
    "data": {"config": {"views": [{"title": "Fake view", "cards": []}]}},
}

INPUT_BOOLEAN = {
    "version": 1,
    "minor_version": 1,
    "key": "input_boolean",
    "data": {"items": [{"id": "fake_guest_mode", "name": "Fake guest mode"}]},
}


def write(base: Path, rel: str, content: str) -> Path:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def ha_config(tmp_path: Path) -> Path:
    """A synthetic Home Assistant config directory."""
    base = tmp_path / "homeassistant"
    write(base, "automations.yaml", AUTOMATIONS)
    write(base, "scripts.yaml", SCRIPTS)
    write(base, "scenes.yaml", "[]\n")
    write(base, "configuration.yaml", "default_config:\n")
    write(base, ".storage/lovelace", json.dumps(LOVELACE, indent=4))
    write(base, ".storage/input_boolean", json.dumps(INPUT_BOOLEAN, indent=4))
    return base


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    return tmp_path / "data" / "repo"


def repo_files(repo: Path) -> set[str]:
    """Files in a repo work tree, excluding .git."""
    return {
        p.relative_to(repo).as_posix()
        for p in repo.rglob("*")
        if p.is_file() and p.relative_to(repo).parts[0] != ".git"
    }
