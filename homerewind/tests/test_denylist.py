"""The denylist must never let secrets into the repository."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import repo_files, write
from homerewind.snapshot import take_snapshot
from homerewind.tracking import discover, find_secret, is_denied, is_tracked

# A syntactically valid but fake JWT (header {"alg":"HS256","typ":"JWT"}).
FAKE_JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJzdWIiOiJmYWtlLXVzZXIiLCJpYXQiOjB9"
    ".ZmFrZXNpZ25hdHVyZWZha2VzaWduYXR1cmU"
)


@pytest.mark.parametrize(
    "path",
    [
        "secrets.yaml",
        "packages/secrets.yaml",
        ".storage/auth",
        ".storage/auth_provider.homeassistant",
        ".storage/auth_module.totp",
        ".storage/onboarding",
        ".storage/cloud",
        "certs/server.pem",
        "certs/server.key",
    ],
)
def test_denied_paths(path: str) -> None:
    assert is_denied(path)
    assert not is_tracked(path)


@pytest.mark.parametrize(
    "path",
    [
        "automations.yaml",
        "scripts.yaml",
        "scenes.yaml",
        ".storage/lovelace",
        ".storage/lovelace.fake_dashboard",
        ".storage/lovelace_dashboards",
        ".storage/input_boolean",
        ".storage/timer",
    ],
)
def test_tracked_paths(path: str) -> None:
    assert not is_denied(path)
    assert is_tracked(path)


@pytest.mark.parametrize(
    "path",
    ["configuration.yaml", ".storage/core.config_entries", ".storage/http", "home-assistant.log"],
)
def test_untracked_paths(path: str) -> None:
    assert not is_tracked(path)


def test_discover_never_returns_denied_files(ha_config: Path) -> None:
    write(ha_config, "secrets.yaml", "fake_password: not-a-real-password\n")
    write(ha_config, ".storage/auth", "{}")
    write(ha_config, ".storage/onboarding", "{}")
    write(ha_config, ".storage/cloud", "{}")
    found = discover(ha_config)
    assert found
    assert not any(is_denied(p) for p in found)
    assert "secrets.yaml" not in found


@pytest.mark.parametrize(
    "text",
    [
        "token: abc123\n",
        "access_token: abc123\n",
        "  refresh_token: 'abc123'\n",
        "mqtt_password: hunter2\n",
        "client_secret: abc\n",
        "api_key: abc\n",
        "apikey: abc\n",
        '{"token": "abc123"}',
        '{\n    "data": {\n        "Access_Token": "abc"\n    }\n}',
        f"url: https://example.invalid/?t={FAKE_JWT}\n",
    ],
)
def test_find_secret_detects_credentials(text: str) -> None:
    assert find_secret(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "password: !secret fake_password\n",
        "api_key: !secret fake_key\n",
        "token:\n",
        '{"token": null}',
        "alias: Rotate tokens\n",
        "entity_id: input_text.fake_password_hint\n",
        "password_entity: input_text.fake\n",
    ],
)
def test_find_secret_ignores_harmless_text(text: str) -> None:
    assert find_secret(text) is None


def test_denied_files_never_reach_the_repo(ha_config: Path, repo_dir: Path) -> None:
    write(ha_config, "secrets.yaml", "fake_password: not-a-real-password\n")
    write(ha_config, ".storage/auth", json.dumps({"data": {"refresh_tokens": []}}))
    take_snapshot(ha_config, repo_dir)

    files = repo_files(repo_dir)
    assert "secrets.yaml" not in files
    assert ".storage/auth" not in files
    history = subprocess.run(
        ["git", "-C", str(repo_dir), "log", "--all", "--name-only", "--format="],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "secrets.yaml" not in history
    assert ".storage/auth" not in history


def test_file_with_token_is_skipped_with_warning(ha_config: Path, repo_dir: Path) -> None:
    lovelace = {"data": {"config": {"views": [], "access_token": "fake-token-value"}}}
    write(ha_config, ".storage/lovelace", json.dumps(lovelace, indent=4))
    result = take_snapshot(ha_config, repo_dir)

    assert ".storage/lovelace" not in repo_files(repo_dir)
    assert any(".storage/lovelace" in w and "credential" in w for w in result.warnings)


def test_file_that_gains_a_token_is_removed(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    assert "scripts.yaml" in repo_files(repo_dir)

    write(ha_config, "scripts.yaml", "fake:\n  sequence: []\n  token: fake-token-value\n")
    result = take_snapshot(ha_config, repo_dir)

    assert result.committed
    assert "scripts.yaml" not in repo_files(repo_dir)


def test_denied_file_planted_in_work_tree_is_removed(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    write(repo_dir, "secrets.yaml", "planted: true\n")
    take_snapshot(ha_config, repo_dir)
    assert "secrets.yaml" not in repo_files(repo_dir)
