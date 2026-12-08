"""Snapshot behaviour: commits, mirroring, abort rules and parse validation."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import AUTOMATIONS, repo_files, write
from homerewind.gitrepo import GitRepo
from homerewind.snapshot import SnapshotAborted, take_snapshot


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_first_snapshot_commits_tracked_files(ha_config: Path, repo_dir: Path) -> None:
    result = take_snapshot(ha_config, repo_dir)

    assert result.committed
    assert repo_files(repo_dir) == {
        "automations.yaml",
        "scripts.yaml",
        "scenes.yaml",
        ".storage/lovelace",
        ".storage/input_boolean",
    }
    assert (repo_dir / "automations.yaml").read_text() == AUTOMATIONS


def test_unchanged_config_makes_no_commit(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    result = take_snapshot(ha_config, repo_dir)
    assert not result.committed
    assert len(GitRepo(repo_dir).log(10)) == 1


def test_change_and_deletion_are_committed(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: Fake\n  entities: {}\n")
    (ha_config / ".storage/input_boolean").unlink()

    result = take_snapshot(ha_config, repo_dir)

    assert result.committed
    assert ".storage/input_boolean" not in repo_files(repo_dir)
    message = _git(repo_dir, "log", "-1", "--format=%B")
    assert "modified: scenes.yaml" in message
    assert "deleted: .storage/input_boolean" in message


def test_fixed_git_identity(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    assert _git(repo_dir, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "HomeRewind <homerewind@local>|HomeRewind <homerewind@local>"
    )


# --- Abort rules -----------------------------------------------------------


def test_abort_when_source_missing(tmp_path: Path, repo_dir: Path) -> None:
    with pytest.raises(SnapshotAborted, match="does not exist"):
        take_snapshot(tmp_path / "missing", repo_dir)
    assert not repo_dir.exists()


def test_abort_when_source_missing_keeps_existing_history(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    before = repo_files(repo_dir)
    shutil.rmtree(ha_config)

    with pytest.raises(SnapshotAborted):
        take_snapshot(ha_config, repo_dir)

    assert repo_files(repo_dir) == before
    assert len(GitRepo(repo_dir).log(10)) == 1


def test_abort_when_no_tracked_files(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    before = repo_files(repo_dir)
    for rel in ["automations.yaml", "scripts.yaml", "scenes.yaml"]:
        (ha_config / rel).unlink()
    shutil.rmtree(ha_config / ".storage")
    # Untracked files alone do not count.
    assert (ha_config / "configuration.yaml").exists()

    with pytest.raises(SnapshotAborted, match="no tracked files"):
        take_snapshot(ha_config, repo_dir)

    assert repo_files(repo_dir) == before
    assert _git(repo_dir, "status", "--porcelain") == ""


def test_abort_when_source_and_repo_overlap(ha_config: Path) -> None:
    with pytest.raises(SnapshotAborted, match="overlap"):
        take_snapshot(ha_config, ha_config / "homerewind")


# --- Parse validation ------------------------------------------------------


def test_invalid_yaml_is_skipped_and_previous_version_kept(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    write(ha_config, "automations.yaml", "- id: broken\n  alias: [unclosed\n")
    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: Fake\n  entities: {}\n")

    result = take_snapshot(ha_config, repo_dir)

    assert result.committed  # the valid change still goes in
    assert (repo_dir / "automations.yaml").read_text() == AUTOMATIONS
    assert "automations.yaml" not in _git(repo_dir, "show", "--name-only", "--format=", "HEAD")
    assert any(w.startswith("automations.yaml") and "invalid YAML" in w for w in result.warnings)


def test_invalid_json_is_skipped_and_previous_version_kept(ha_config: Path, repo_dir: Path) -> None:
    take_snapshot(ha_config, repo_dir)
    original = (repo_dir / ".storage/lovelace").read_text()
    write(ha_config, ".storage/lovelace", '{"data": {"config": ')

    result = take_snapshot(ha_config, repo_dir)

    assert not result.committed
    assert (repo_dir / ".storage/lovelace").read_text() == original
    assert any(w.startswith(".storage/lovelace") and "invalid JSON" in w for w in result.warnings)


def test_invalid_file_on_first_run_is_not_committed(ha_config: Path, repo_dir: Path) -> None:
    write(ha_config, "scripts.yaml", "fake: [\n")
    result = take_snapshot(ha_config, repo_dir)
    assert result.committed
    assert "scripts.yaml" not in repo_files(repo_dir)
    assert "automations.yaml" in repo_files(repo_dir)


def test_non_utf8_file_is_skipped(ha_config: Path, repo_dir: Path) -> None:
    (ha_config / "scenes.yaml").write_bytes(b"\xff\xfe not utf-8")
    result = take_snapshot(ha_config, repo_dir)
    assert "scenes.yaml" not in repo_files(repo_dir)
    assert any("UTF-8" in w for w in result.warnings)


def test_home_assistant_yaml_tags_are_accepted(ha_config: Path, repo_dir: Path) -> None:
    # scripts.yaml in the fixture uses !include; add !secret and !input too.
    write(ha_config, "automations.yaml", AUTOMATIONS + "  variables:\n    x: !input fake\n")
    write(ha_config, "scenes.yaml", "- name: Fake\n  entities: !include_dir_named fake\n")
    result = take_snapshot(ha_config, repo_dir)
    assert result.warnings == []
    assert {"automations.yaml", "scripts.yaml", "scenes.yaml"} <= repo_files(repo_dir)


def test_repeated_warnings_are_only_new_once(ha_config: Path, repo_dir: Path) -> None:
    write(ha_config, "scripts.yaml", "fake: [\n")
    first = take_snapshot(ha_config, repo_dir)
    second = take_snapshot(ha_config, repo_dir)
    assert first.new_warnings
    assert second.warnings == first.warnings
    assert second.new_warnings == []
