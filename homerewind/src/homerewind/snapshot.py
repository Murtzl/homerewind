"""Copy the tracked files into the git repository and commit any change."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from homerewind.gitrepo import GitRepo
from homerewind.tracking import discover, find_secret, is_denied
from homerewind.validate import ParseError, check_parses

# Where the last round's warnings are kept, so repeated warnings are not
# logged again every few minutes. Lives inside .git so it is never committed.
_WARNINGS_FILE = "homerewind-warnings.json"


class SnapshotAborted(RuntimeError):
    """Raised when a snapshot must not touch the repository at all."""


_UNSAFE_IDENT_RE = re.compile(r"[<>\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Attribution:
    """Who made a change and why, recorded as the commit author and subject."""

    name: str
    email: str
    subject: str
    details: str = ""

    def author(self) -> str:
        name = _UNSAFE_IDENT_RE.sub("", self.name).strip() or "Unknown"
        email = _UNSAFE_IDENT_RE.sub("", self.email).strip() or "unknown@homerewind.local"
        return f"{name} <{email}>"


# Called with the changed paths of a snapshot; returns who to credit, or None.
Attributor = Callable[[list[str]], Attribution | None]


@dataclass
class SnapshotResult:
    commit: str | None = None
    changes: list[str] = field(default_factory=list)
    attribution: Attribution | None = None
    warnings: list[str] = field(default_factory=list)
    new_warnings: list[str] = field(default_factory=list)

    @property
    def committed(self) -> bool:
        return self.commit is not None


def take_snapshot(
    source: Path,
    repo_path: Path,
    attribute: Attributor | None = None,
    extra: tuple[str, ...] = (),
) -> SnapshotResult:
    """Mirror the tracked files of ``source`` into the repo at ``repo_path``.

    Safety rules:
    - If ``source`` is missing or holds no tracked files, nothing is changed
      (otherwise an unmounted config folder would delete the whole history's
      latest state).
    - Files that do not parse are skipped this round; their last committed
      version is kept, not deleted.
    - Files that look like they contain credentials are never written, and are
      removed from the work tree if an earlier version was committed.
    - Denylisted paths are removed from the work tree if they ever appear.

    ``attribute`` may name an author and subject for the commit, given the
    changed paths; by default the commit is made as HomeRewind. ``extra``:
    user patterns tracked in addition to the built-in ones.
    """
    source = source.resolve()
    repo_path = repo_path.resolve()
    if not source.is_dir():
        raise SnapshotAborted(f"source directory {source} does not exist")
    if repo_path == source or repo_path.is_relative_to(source) or source.is_relative_to(repo_path):
        raise SnapshotAborted("source and repository directories must not overlap")

    candidates = discover(source, extra)
    if not candidates:
        raise SnapshotAborted(f"no tracked files found in {source}")

    repo = GitRepo(repo_path)
    repo.ensure_initialized()
    result = SnapshotResult()

    keep: set[str] = set()
    for rel in candidates:
        content = (source / rel).read_bytes()
        try:
            check_parses(rel, content)
        except ParseError as err:
            result.warnings.append(f"{rel}: skipped this round, {err}")
            keep.add(rel)  # keep the last committed version
            continue
        secret = find_secret(content.decode("utf-8"))
        if secret is not None:
            result.warnings.append(
                f"{rel}: not tracked, looks like it contains a credential ({secret})"
            )
            continue
        _write_if_changed(repo_path / rel, content)
        keep.add(rel)

    _remove_untracked(repo_path, keep)

    changes = repo.stage_all()
    if changes:
        result.changes = changes
        message = _commit_message(changes)
        author = None
        if attribute is not None:
            result.attribution = attribute([line[3:] for line in changes])
        if result.attribution is not None:
            attr = result.attribution
            body = message.partition("\n\n")[2]
            message = attr.subject.replace("\n", " ").strip() + "\n\n"
            if attr.details:
                message += attr.details.strip() + "\n\n"
            message += body
            author = attr.author()
        result.commit = repo.commit(message, author=author)

    result.new_warnings = _filter_new_warnings(repo_path, result.warnings)
    return result


def _write_if_changed(target: Path, content: bytes) -> None:
    if target.is_file() and target.read_bytes() == content:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".homerewind-tmp")
    tmp.write_bytes(content)
    tmp.replace(target)


def _remove_untracked(repo_path: Path, keep: set[str]) -> None:
    """Delete every work tree file that is not in ``keep`` (or is denied)."""
    for path in sorted(repo_path.rglob("*"), reverse=True):
        rel_parts = path.relative_to(repo_path).parts
        if rel_parts[0] == ".git":
            continue
        rel = path.relative_to(repo_path).as_posix()
        if path.is_dir() and not path.is_symlink():
            if not any(path.iterdir()):
                path.rmdir()
            continue
        if rel not in keep or is_denied(rel):
            path.unlink()


def _commit_message(changes: list[str]) -> str:
    labels = {"A": "added", "M": "modified", "D": "deleted"}
    lines = []
    for line in changes:
        code, rel = line[:2].strip(), line[3:]
        lines.append(f"- {labels.get(code[:1], code)}: {rel}")
    noun = "file" if len(changes) == 1 else "files"
    return f"Snapshot: {len(changes)} {noun} changed\n\n" + "\n".join(lines)


def _filter_new_warnings(repo_path: Path, warnings: list[str]) -> list[str]:
    state_file = repo_path / ".git" / _WARNINGS_FILE
    try:
        previous = set(json.loads(state_file.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        previous = set()
    state_file.write_text(json.dumps(sorted(warnings)), encoding="utf-8")
    return [w for w in warnings if w not in previous]
