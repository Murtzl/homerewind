"""Warn in Home Assistant when a snapshot deletes many items at once.

Deleting several automations or helpers in one go is rarely intended (a bad
copy-paste in YAML, a broken package, a misclick in bulk edit). After each
commit, HomeRewind counts the items that disappeared and, at or above a
threshold, creates a persistent notification in Home Assistant.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from homerewind import history, restore
from homerewind.gitrepo import GitError, GitRepo
from homerewind.haapi import HAClient, HAError
from homerewind.snapshot import SnapshotResult

NOTIFICATION_PREFIX = "homerewind_"
MAX_LISTED = 10


@dataclass
class Deleted:
    path: str
    noun: str
    names: list[str] = field(default_factory=list)


def deleted_items(repo: GitRepo, sha: str) -> list[Deleted]:
    """Restorable items that a snapshot removed, per file."""
    parent = repo.run("rev-parse", "--verify", "--quiet", f"{sha}^", check=False)
    if parent.returncode != 0:
        return []  # the first snapshot deletes nothing
    parent_sha = parent.stdout.strip()
    found: list[Deleted] = []
    for change in history.get_snapshot(repo, sha).files:
        kind = restore.file_kind(change.path)
        if kind is None or change.status == "A":
            continue
        try:
            before = restore.parse_items(
                change.path, history.file_content(repo, parent_sha, change.path, limit=None)[0]
            )
            after_text = (
                None
                if change.status == "D"
                else history.file_content(repo, sha, change.path, limit=None)[0]
            )
            after = restore.parse_items(change.path, after_text)
        except (history.NotFound, restore.RestoreError):
            continue
        gone = [item.name for item_id, item in before.items() if item_id not in after]
        if gone:
            found.append(Deleted(change.path, kind.noun, sorted(gone, key=str.lower)))
    return found


def message(short: str, deleted: list[Deleted]) -> tuple[str, str]:
    """Title and Markdown body of the notification."""
    total = sum(len(d.names) for d in deleted)
    title = f"HomeRewind: {total} items deleted"
    lines = [f"Snapshot `{short}` removed {total} items:", ""]
    for entry in deleted:
        shown = entry.names[:MAX_LISTED]
        more = len(entry.names) - len(shown)
        names = ", ".join(shown) + (f" and {more} more" if more else "")
        lines.append(f"- {len(entry.names)} {entry.noun}(s) from `{entry.path}`: {names}")
    lines += [
        "",
        "If this was not intended, open HomeRewind in the sidebar, pick the snapshot "
        "before this one and restore the items.",
    ]
    return title, "\n".join(lines)


class Alerter:
    """Called after every snapshot; notifies Home Assistant about mass deletions."""

    def __init__(self, repo: GitRepo, client: HAClient, threshold: int) -> None:
        self.repo = repo
        self.client = client
        self.threshold = threshold

    def __call__(self, result: SnapshotResult) -> None:
        # Restores done through HomeRewind are intended, so never alert on them.
        if not result.committed or result.attribution is not None or self.threshold <= 0:
            return
        try:
            sha = self.repo.resolve(result.commit or "HEAD")
            deleted = deleted_items(self.repo, sha)
            if sum(len(d.names) for d in deleted) < self.threshold:
                return
            short = sha[:7]
            title, body = message(short, deleted)
            self.client.post(
                "services/persistent_notification/create",
                {"title": title, "message": body, "notification_id": NOTIFICATION_PREFIX + short},
            )
            print(f"Notified Home Assistant: {title.removeprefix('HomeRewind: ')}", flush=True)
        except (HAError, GitError, history.NotFound, OSError, ValueError) as err:
            print(f"WARNING: could not send the deletion alert: {err}", file=sys.stderr)
        except Exception as err:  # an alert must never break the snapshot loop
            print(f"WARNING: deletion alert failed: {err}", file=sys.stderr)
