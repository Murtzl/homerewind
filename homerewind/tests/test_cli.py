"""End-to-end tests of the command line interface."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import write
from homerewind.cli import main


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def test_snapshot_log_diff_roundtrip(
    ha_config: Path, repo_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ["--source", str(ha_config), "--repo", str(repo_dir)]

    code, out, _ = _run(capsys, *base, "snapshot", "--show-log", "5")
    assert code == 0
    assert out.startswith("Snapshot ")
    assert "Snapshot: 5 files changed" in out

    # No change: no output at all.
    code, out, err = _run(capsys, *base, "snapshot", "--show-log", "5")
    assert (code, out, err) == (0, "", "")

    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: Fake\n  entities: {}\n")
    _run(capsys, *base, "snapshot")

    code, out, _ = _run(capsys, *base, "log")
    lines = out.strip().splitlines()
    assert code == 0
    assert len(lines) == 2
    newest = lines[0].split()[0]

    code, out, _ = _run(capsys, *base, "diff", newest)
    assert code == 0
    assert "Author:     HomeRewind <homerewind@local>" in out
    assert "+- id: fake_scene" in out
    assert "-[]" in out


def test_log_without_snapshots(repo_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run(capsys, "--repo", str(repo_dir), "log")
    assert code == 0
    assert out.strip() == "No snapshots yet."


def test_diff_unknown_commit(
    ha_config: Path, repo_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ["--source", str(ha_config), "--repo", str(repo_dir)]
    _run(capsys, *base, "snapshot")
    code, out, err = _run(capsys, *base, "diff", "--", "--output=/tmp/x")
    assert code == 1
    assert out == ""
    assert "unknown commit" in err


def test_snapshot_abort_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run(
        capsys, "--source", str(tmp_path / "missing"), "--repo", str(tmp_path / "r"), "snapshot"
    )
    assert code == 2
    assert out == ""
    assert "snapshot aborted" in err
