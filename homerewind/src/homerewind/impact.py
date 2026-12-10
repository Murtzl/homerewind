"""Impact check: entities that a snapshot removed or renamed but that are still used.

Home Assistant does not update automations, scripts, scenes or dashboards when
an entity is deleted or its entity id is changed. The references keep pointing
at the old id and fail quietly. After each snapshot that changes the entity
registry, HomeRewind compares it with the previous snapshot and searches the
snapshot's other tracked files for the old entity ids.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

from homerewind import history, restore
from homerewind.gitrepo import GitError, GitRepo
from homerewind.haapi import HAClient, HAError
from homerewind.snapshot import SnapshotResult
from homerewind.tracking import is_denied

ENTITY_REGISTRY = ".storage/core.entity_registry"
NOTIFICATION_PREFIX = "homerewind_impact_"
MAX_LISTED = 10
# Registry-style files describe entities; they are not consumers of them.
_NOT_CONSUMERS = (".storage/core.", ".storage/person", ".storage/zone")
_ENTITY_ID_RE = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")


@dataclass(frozen=True)
class EntityChange:
    entity_id: str  # the id before the snapshot
    name: str
    new_entity_id: str | None = None  # set when the entity was renamed

    @property
    def renamed(self) -> bool:
        return self.new_entity_id is not None


@dataclass
class Reference:
    path: str
    # Item names (automations, helpers, dashboards, ...) for restorable
    # files; line numbers for any other file.
    items: list[str] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)

    @property
    def where(self) -> str:
        if self.items:
            return f"{self.path}: " + ", ".join(self.items)
        return f"{self.path}: line " + ", ".join(str(n) for n in self.lines)


@dataclass
class Impact:
    change: EntityChange
    references: list[Reference] = field(default_factory=list)


@dataclass
class ImpactReport:
    changes: list[EntityChange] = field(default_factory=list)
    impacts: list[Impact] = field(default_factory=list)  # changes still referenced

    @property
    def removed(self) -> list[EntityChange]:
        return [c for c in self.changes if not c.renamed]

    @property
    def renamed(self) -> list[EntityChange]:
        return [c for c in self.changes if c.renamed]


def _entities(text: str | None) -> dict[str, dict[str, Any]]:
    """Registry entries by their stable registry id."""
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    entries = data.get("data", {}).get("entities") if isinstance(data, dict) else None
    found: dict[str, dict[str, Any]] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        reg_id, entity_id = entry.get("id"), entry.get("entity_id")
        if isinstance(entity_id, str) and _ENTITY_ID_RE.fullmatch(entity_id):
            found[str(reg_id) if reg_id else entity_id] = entry
    return found


def _display_name(entry: dict[str, Any]) -> str:
    name = entry.get("name") or entry.get("original_name") or entry["entity_id"]
    return str(name)[:100]


def entity_changes(before: str | None, after: str | None) -> list[EntityChange]:
    """Entities whose id disappeared between two versions of the entity registry."""
    old, new = _entities(before), _entities(after)
    now_used = {entry["entity_id"] for entry in new.values()}
    changes: list[EntityChange] = []
    for reg_id, entry in old.items():
        entity_id = entry["entity_id"]
        if entity_id in now_used:
            continue  # unchanged, or another entity took over the id
        renamed = new.get(reg_id)
        changes.append(
            EntityChange(
                entity_id,
                _display_name(entry),
                renamed["entity_id"] if renamed is not None else None,
            )
        )
    return sorted(changes, key=lambda c: c.entity_id)


def _pattern(entity_ids: list[str]) -> re.Pattern[str]:
    """Matches any of the ids as a whole token (``light.a`` not in ``light.ab``).

    ``states.light.a`` (template syntax) counts as a reference; ``x.light.a``
    or ``my_light.a`` do not.
    """
    alternatives = "|".join(re.escape(e) for e in sorted(entity_ids, key=len, reverse=True))
    return re.compile(r"(?:(?<=states\.)|(?<![\w.]))(" + alternatives + r")(?![\w])")


def find_references(files: dict[str, str], entity_ids: list[str]) -> dict[str, list[Reference]]:
    """Where each entity id is used, by entity id. ``files``: path -> content."""
    if not entity_ids:
        return {}
    pattern = _pattern(entity_ids)
    found: dict[str, list[Reference]] = {}
    for path in sorted(files):
        text = files[path]
        if not pattern.search(text):
            continue
        per_id: dict[str, Reference] = {}
        if restore.file_kind(path) is not None:
            try:
                items = restore.parse_items(path, text)
            except restore.RestoreError:
                items = None
            for item in (items or {}).values():
                blob = json.dumps(item.config, ensure_ascii=False, default=str)
                for entity_id in dict.fromkeys(m.group(1) for m in pattern.finditer(blob)):
                    ref = per_id.setdefault(entity_id, Reference(path))
                    ref.items.append(item.name)
            if items is not None:
                for entity_id, ref in per_id.items():
                    found.setdefault(entity_id, []).append(ref)
                continue
        for number, line in enumerate(text.splitlines(), start=1):
            for entity_id in dict.fromkeys(m.group(1) for m in pattern.finditer(line)):
                per_id.setdefault(entity_id, Reference(path)).lines.append(number)
        for entity_id, ref in per_id.items():
            found.setdefault(entity_id, []).append(ref)
    return found


def _is_consumer(path: str) -> bool:
    return not is_denied(path) and not path.startswith(_NOT_CONSUMERS)


def snapshot_files(repo: GitRepo, sha: str) -> dict[str, str]:
    """The files of a snapshot that can reference entities, with their content."""
    out = repo.run("-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", sha).stdout
    files: dict[str, str] = {}
    for path in out.splitlines():
        if path and _is_consumer(path):
            try:
                files[path] = history.file_content(repo, sha, path, limit=None)[0]
            except history.NotFound:
                continue
    return files


def check(repo: GitRepo, sha: str) -> ImpactReport:
    """Entities a snapshot removed or renamed, and which of them are still referenced."""
    snapshot = history.get_snapshot(repo, sha)
    if not any(f.path == ENTITY_REGISTRY and f.status != "A" for f in snapshot.files):
        return ImpactReport()
    parent = repo.run("rev-parse", "--verify", "--quiet", f"{sha}^", check=False)
    if parent.returncode != 0:
        return ImpactReport()
    try:
        before = history.file_content(repo, parent.stdout.strip(), ENTITY_REGISTRY, limit=None)[0]
    except history.NotFound:
        return ImpactReport()
    try:
        after: str | None = history.file_content(repo, sha, ENTITY_REGISTRY, limit=None)[0]
    except history.NotFound:
        after = None
    changes = entity_changes(before, after)
    if not changes:
        return ImpactReport()
    references = find_references(snapshot_files(repo, sha), [c.entity_id for c in changes])
    impacts = [Impact(c, references[c.entity_id]) for c in changes if c.entity_id in references]
    return ImpactReport(changes, impacts)


def message(short: str, report: ImpactReport) -> tuple[str, str]:
    """Title and Markdown body of the notification."""
    count = len(report.impacts)
    title = f"HomeRewind: {count} {'entity is' if count == 1 else 'entities are'} still in use"
    lines = [
        f"Snapshot `{short}` removed or renamed entities that are still referenced:",
        "",
    ]
    for impact in report.impacts[:MAX_LISTED]:
        change = impact.change
        what = f"renamed to `{change.new_entity_id}`" if change.renamed else "removed"
        where = "; ".join(ref.where for ref in impact.references)
        lines.append(f"- `{change.entity_id}` ({change.name}) {what}, used in {where}")
    if count > MAX_LISTED:
        lines.append(f"- and {count - MAX_LISTED} more")
    lines += [
        "",
        "Update these references, or open the snapshot in HomeRewind for details.",
    ]
    return title, "\n".join(lines)


class ImpactNotifier:
    """Called after every snapshot; notifies Home Assistant about broken references."""

    def __init__(self, repo: GitRepo, client: HAClient) -> None:
        self.repo = repo
        self.client = client

    def __call__(self, result: SnapshotResult) -> None:
        if not result.committed:
            return
        try:
            sha = self.repo.resolve(result.commit or "HEAD")
            report = check(self.repo, sha)
            if not report.impacts:
                return
            short = sha[:7]
            title, body = message(short, report)
            self.client.post(
                "services/persistent_notification/create",
                {"title": title, "message": body, "notification_id": NOTIFICATION_PREFIX + short},
            )
            print(f"Notified Home Assistant: {title.removeprefix('HomeRewind: ')}", flush=True)
        except (HAError, GitError, history.NotFound, OSError, ValueError) as err:
            print(f"WARNING: could not send the impact alert: {err}", file=sys.stderr)
        except Exception as err:  # an alert must never break the snapshot loop
            print(f"WARNING: impact check failed: {err}", file=sys.stderr)
