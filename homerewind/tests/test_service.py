"""Tests of the snapshot service: locking and attribution. All content is synthetic."""

from __future__ import annotations

import threading
from pathlib import Path

from conftest import write
from homerewind.gitrepo import GitRepo
from homerewind.service import SnapshotService
from homerewind.snapshot import Attribution, SnapshotResult

FAKE = Attribution(name="Fake <User>\n", email="fake@example.invalid", subject="Fake restore")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _author(repo: Path) -> str:
    return GitRepo(repo).run("log", "-1", "--format=%an <%ae>|%s").stdout.strip()


def test_expected_change_is_credited_once(ha_config: Path, repo_dir: Path) -> None:
    reports: list[SnapshotResult] = []
    service = SnapshotService(ha_config, repo_dir, reports.append)
    service.snapshot()
    service.expect("scenes.yaml", FAKE)

    # A change to another file is not credited and does not use up the expectation.
    write(ha_config, "automations.yaml", "- id: fake\n  alias: Fake\n")
    assert service.snapshot().attribution is None
    assert _author(repo_dir).startswith("HomeRewind <homerewind@local>|Snapshot:")

    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: Fake\n")
    assert service.snapshot().attribution == FAKE
    # Characters that would break the author line are removed.
    assert _author(repo_dir) == "Fake User <fake@example.invalid>|Fake restore"
    assert len(reports) == 3

    write(ha_config, "scenes.yaml", "[]\n")
    assert service.snapshot().attribution is None


def test_expectation_expires(ha_config: Path, repo_dir: Path) -> None:
    clock = Clock()
    service = SnapshotService(ha_config, repo_dir, clock=clock)
    service.snapshot()
    service.expect("scenes.yaml", FAKE, ttl=60)
    clock.now += 61
    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: Fake\n")
    assert service.snapshot().attribution is None


def test_two_expectations_in_one_snapshot(ha_config: Path, repo_dir: Path) -> None:
    service = SnapshotService(ha_config, repo_dir)
    service.snapshot()
    other = Attribution(name="Other", email="o@example.invalid", subject="Other restore")
    service.expect("scenes.yaml", FAKE)
    service.expect("automations.yaml", other)
    write(ha_config, "scenes.yaml", "- id: fake_scene\n  name: Fake\n")
    write(ha_config, "automations.yaml", "- id: fake\n  alias: Fake\n")
    result = service.snapshot()
    assert result.attribution is not None
    assert result.attribution.subject == "Fake restore (and 1 more)"
    body = GitRepo(repo_dir).run("log", "-1", "--format=%B").stdout
    assert "Other restore" in body
    assert "- modified: scenes.yaml" in body


def test_snapshots_are_serialised(ha_config: Path, repo_dir: Path) -> None:
    service = SnapshotService(ha_config, repo_dir)
    errors: list[BaseException] = []

    def run(i: int) -> None:
        try:
            write(
                ha_config, ".storage/input_number", f'{{"data": {{"items": [{{"id": "n{i}"}}]}}}}'
            )
            service.snapshot()
        except BaseException as err:  # pragma: no cover - reported below
            errors.append(err)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert GitRepo(repo_dir).run("status", "--porcelain").stdout == ""
