"""Tests of v0.5 tracking: registries and user extra patterns. All content is synthetic."""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

import pytest

from conftest import repo_files, write
from homerewind import cli
from homerewind.snapshot import take_snapshot
from homerewind.tracking import (
    discover,
    extra_watch_dirs,
    is_tracked,
    matches_extra,
    validate_extra,
)
from homerewind.watcher import EventSource, WatcherFailed

PACKAGES = ("packages/*.yaml",)
DEEP = ("packages/**/*.yaml",)


@pytest.mark.parametrize(
    "path",
    [
        ".storage/core.area_registry",
        ".storage/core.floor_registry",
        ".storage/core.label_registry",
        ".storage/core.category_registry",
        ".storage/core.device_registry",
        ".storage/core.entity_registry",
        ".storage/zone",
        ".storage/person",
    ],
)
def test_registries_are_tracked(path: str) -> None:
    assert is_tracked(path)


@pytest.mark.parametrize(
    "path", [".storage/core.config_entries", ".storage/core.restore_state", ".storage/http"]
)
def test_other_storage_stays_untracked(path: str) -> None:
    assert not is_tracked(path)
    assert not is_tracked(path, ("*.yaml", "packages/**/*.yaml"))


@pytest.mark.parametrize(
    "pattern",
    ["packages/*.yaml", "packages/**/*.yaml", "custom.yml", "templates/sensor_?.yaml", " x.yaml "],
)
def test_valid_extra_patterns(pattern: str) -> None:
    assert validate_extra(pattern) == pattern.strip()


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "/config/packages/*.yaml",
        "../secrets.yaml",
        "packages/../x.yaml",
        ".storage/core.config_entries",
        ".storage/*.yaml",
        "packages/.hidden/x.yaml",
        "packages/*",
        "packages/*.json",
        "packages\\x.yaml",
        "packages//x.yaml",
        "packages/**",
        "x" * 300 + ".yaml",
    ],
)
def test_invalid_extra_patterns(pattern: str) -> None:
    with pytest.raises(ValueError):
        validate_extra(pattern)


def test_extra_matching() -> None:
    assert matches_extra("packages/heating.yaml", PACKAGES)
    assert not matches_extra("packages/sub/heating.yaml", PACKAGES)
    assert matches_extra("packages/heating.yaml", DEEP)
    assert matches_extra("packages/a/b/heating.yaml", DEEP)
    assert not matches_extra("other/heating.yaml", DEEP)
    assert is_tracked("packages/heating.yaml", PACKAGES)
    # The denylist wins over any user pattern.
    assert not is_tracked("packages/secrets.yaml", PACKAGES)
    assert not is_tracked("secrets.yaml", ("*.yaml",))
    assert not is_tracked("packages/heating.yaml")


def test_extra_watch_dirs() -> None:
    assert extra_watch_dirs(("packages/*.yaml", "custom.yaml")) == ({"packages", ""}, set())
    assert extra_watch_dirs(("packages/**/*.yaml",)) == (set(), {"packages"})
    assert extra_watch_dirs(("*/sensors.yaml",)) == (set(), {""})


def test_snapshot_with_extra_files(ha_config: Path, repo_dir: Path, tmp_path: Path) -> None:
    write(ha_config, "packages/heating.yaml", "input_number:\n  fake_target:\n    min: 5\n")
    write(ha_config, "packages/sub/deep.yaml", "fake: 1\n")
    write(ha_config, "packages/secrets.yaml", "fake_password: not-real\n")
    write(ha_config, "packages/mqtt.yaml", "mqtt:\n  fake_password: not-a-real-one\n")
    write(ha_config, ".storage/core.area_registry", json.dumps({"data": {"areas": []}}))
    # A symlinked folder must not lead out of the config folder.
    outside = tmp_path / "outside"
    write(outside, "leak.yaml", "fake: leak\n")
    (ha_config / "packages" / "link").symlink_to(outside, target_is_directory=True)

    result = take_snapshot(ha_config, repo_dir, extra=DEEP)
    files = repo_files(repo_dir)
    assert "packages/heating.yaml" in files
    assert "packages/sub/deep.yaml" in files
    assert ".storage/core.area_registry" in files
    assert "packages/secrets.yaml" not in files
    assert "packages/mqtt.yaml" not in files
    assert "packages/link/leak.yaml" not in files
    assert any("packages/mqtt.yaml" in w and "credential" in w for w in result.warnings)
    assert "packages/link/leak.yaml" not in discover(ha_config, DEEP)

    # Removing the pattern removes the files from the latest snapshot.
    result = take_snapshot(ha_config, repo_dir)
    assert "packages/heating.yaml" not in repo_files(repo_dir)
    assert any(line.endswith("packages/heating.yaml") for line in result.changes)


@pytest.mark.parametrize("extra", [PACKAGES, DEEP])
def test_event_source_watches_extra_folders(ha_config: Path, extra: tuple[str, ...]) -> None:
    write(ha_config, "packages/sub/.keep.yaml", "")
    events: queue.Queue[set[str] | WatcherFailed] = queue.Queue()
    stop = threading.Event()
    source = EventSource(ha_config, events, stop, poll_delay_ms=100, extra=extra)
    source.start("polling")
    seen: set[str] = set()
    try:
        time.sleep(1.5)  # let the watcher finish its initial scan
        write(ha_config, "packages/heating.yaml", "fake: 1\n")
        write(ha_config, "packages/sub/deep.yaml", "fake: 2\n")
        write(ha_config, "packages/notes.txt", "not tracked\n")
        end = time.monotonic() + 10
        while time.monotonic() < end and "packages/heating.yaml" not in seen:
            try:
                item = events.get(timeout=0.5)
            except queue.Empty:
                continue
            assert not isinstance(item, WatcherFailed), item.error
            seen |= item
        time.sleep(1)
        while not events.empty():
            item = events.get()
            assert not isinstance(item, WatcherFailed)
            seen |= item
    finally:
        stop.set()
    expected = {"packages/heating.yaml"}
    if extra == DEEP:
        expected.add("packages/sub/deep.yaml")
    assert seen == expected


def test_cli_ignores_invalid_extra_patterns(
    ha_config: Path, repo_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(ha_config, "packages/heating.yaml", "fake: 1\n")
    code = cli.main(
        [
            "--source",
            str(ha_config),
            "--repo",
            str(repo_dir),
            "--extra",
            "packages/*.yaml",
            "--extra",
            ".storage/core.config_entries",
            "snapshot",
        ]
    )
    assert code == 0
    err = capsys.readouterr().err
    assert "ignoring extra pattern '.storage/core.config_entries'" in err
    assert "packages/heating.yaml" in repo_files(repo_dir)
