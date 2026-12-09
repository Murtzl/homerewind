"""Read-only queries on the snapshot repository, for the web UI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from homerewind.gitrepo import GitError, GitRepo

# Upper bounds so a huge dashboard file cannot make a page unusable.
MAX_DIFF_LINES = 3000
MAX_FILE_BYTES = 1_000_000

STATUS_LABELS = {"A": "added", "M": "modified", "D": "deleted"}

_SHA_RE = re.compile(r"[0-9a-f]{4,40}")
_HUNK_RE = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)")
_RECORD_SEP = "\x1e"
_FIELD_SEP = "\x1f"
# Paths are printed verbatim; quoting would make them unusable as links.
_GIT_OPTS = ("-c", "core.quotePath=false")
_LOG_FORMAT = f"--format={_RECORD_SEP}%H{_FIELD_SEP}%h{_FIELD_SEP}%aI{_FIELD_SEP}%an{_FIELD_SEP}%s"
# Commits made by HomeRewind itself; anything else names the user who caused it.
_DEFAULT_AUTHOR = "HomeRewind"


class NotFound(LookupError):
    """Raised when a snapshot or a file in it does not exist."""


@dataclass(frozen=True)
class FileChange:
    status: str
    path: str

    @property
    def label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)


@dataclass(frozen=True)
class Snapshot:
    sha: str
    short: str
    date: datetime
    subject: str
    files: tuple[FileChange, ...] = ()
    author: str = _DEFAULT_AUTHOR

    @property
    def by_user(self) -> str | None:
        """The user a snapshot is credited to, or None for automatic snapshots."""
        return None if self.author == _DEFAULT_AUTHOR else self.author


@dataclass(frozen=True)
class DiffLine:
    kind: str  # "add", "del", "ctx", "hunk" or "meta"
    text: str
    old: int | None = None
    new: int | None = None


@dataclass
class FileDiff:
    path: str
    lines: list[DiffLine] = field(default_factory=list)
    added: int = 0
    removed: int = 0
    binary: bool = False
    truncated: bool = False


@dataclass(frozen=True)
class FileStat:
    status: str
    path: str
    added: int
    removed: int

    @property
    def label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)


def valid_path(path: str) -> bool:
    """Accept only plain relative paths, as written by a snapshot."""
    if not path or len(path) > 512 or "\x00" in path or "\n" in path:
        return False
    if path.startswith(("/", "-", ":")) or "\\" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def resolve_snapshot(repo: GitRepo, ref: str) -> str:
    """Return the full sha for an abbreviated or full snapshot id."""
    if not _SHA_RE.fullmatch(ref):
        raise NotFound(ref)
    try:
        return repo.resolve(ref)
    except GitError as err:
        raise NotFound(ref) from err


def count_snapshots(repo: GitRepo) -> int:
    if not repo.has_commits():
        return 0
    return int(repo.run("rev-list", "--count", "HEAD").stdout.strip() or 0)


def list_snapshots(
    repo: GitRepo,
    *,
    skip: int = 0,
    limit: int = 30,
    path: str | None = None,
    path_query: str | None = None,
    content: str | None = None,
) -> list[Snapshot]:
    """Snapshots, newest first, each with the files it changed.

    ``path`` limits the list to snapshots that changed exactly that file,
    ``path_query`` to snapshots that changed a file whose path contains the
    text (case-insensitive), ``content`` to snapshots that added or removed
    the text somewhere (git's pickaxe, case-sensitive).
    """
    if not repo.has_commits():
        return []
    args = [
        *_GIT_OPTS,
        "log",
        "--no-renames",
        "--name-status",
        _LOG_FORMAT,
        f"--skip={max(skip, 0)}",
        f"--max-count={max(limit, 1)}",
    ]
    if content:
        args.append(f"-S{content}")
    pathspec: list[str] = []
    if path:
        pathspec = [f":(literal){path}"]
    elif path_query:
        pathspec = [f":(icase)*{path_query}*"]
        args.append("--full-diff")
    if content:
        args.append("--full-diff")
    out = repo.run(*args, "--", *pathspec).stdout
    return [_parse_record(rec) for rec in out.split(_RECORD_SEP) if rec.strip()]


def _parse_record(record: str) -> Snapshot:
    header, _, body = record.partition("\n")
    sha, short, date, author, subject = header.split(_FIELD_SEP, 4)
    files = []
    for line in body.splitlines():
        status, sep, file_path = line.partition("\t")
        if sep:
            files.append(FileChange(status=status[:1], path=file_path))
    return Snapshot(
        sha=sha,
        short=short,
        date=datetime.fromisoformat(date),
        subject=subject,
        files=tuple(files),
        author=author,
    )


def get_snapshot(repo: GitRepo, sha: str) -> Snapshot:
    out = repo.run(
        *_GIT_OPTS,
        "show",
        "--no-renames",
        "--name-status",
        _LOG_FORMAT,
        sha,
    ).stdout
    return _parse_record(out.lstrip(_RECORD_SEP))


def file_stats(repo: GitRepo, sha: str) -> list[FileStat]:
    """Per-file status and line counts of one snapshot."""
    snapshot = get_snapshot(repo, sha)
    out = repo.run(*_GIT_OPTS, "show", "--no-renames", "--numstat", "--format=", sha).stdout
    counts: dict[str, tuple[int, int]] = {}
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            added, removed, file_path = parts
            counts[file_path] = (
                int(added) if added.isdigit() else 0,
                int(removed) if removed.isdigit() else 0,
            )
    return [
        FileStat(f.status, f.path, *counts.get(f.path, (0, 0)))
        for f in sorted(snapshot.files, key=lambda f: f.path)
    ]


def file_diff(repo: GitRepo, sha: str, path: str) -> FileDiff:
    """The change one snapshot made to one file, parsed for display."""
    out = repo.run(
        *_GIT_OPTS,
        "show",
        "--no-renames",
        "--no-ext-diff",
        "--no-color",
        "--patch",
        "--format=",
        sha,
        "--",
        f":(literal){path}",
    ).stdout
    if not out.strip():
        raise NotFound(path)
    return parse_diff(path, out)


def parse_diff(path: str, patch: str) -> FileDiff:
    diff = FileDiff(path=path)
    old = new = 0
    in_hunks = False
    for raw in patch.splitlines():
        if not in_hunks:
            if raw.startswith("Binary files"):
                diff.binary = True
            if not raw.startswith("@@"):
                continue
            in_hunks = True
        if raw.startswith("@@"):
            match = _HUNK_RE.match(raw)
            if match:
                old, new = int(match.group(1)), int(match.group(2))
            line = DiffLine("hunk", raw)
        elif raw.startswith("+"):
            diff.added += 1
            line = DiffLine("add", raw[1:], new=new)
            new += 1
        elif raw.startswith("-"):
            diff.removed += 1
            line = DiffLine("del", raw[1:], old=old)
            old += 1
        elif raw.startswith("\\"):
            line = DiffLine("meta", raw[1:].strip())
        else:
            line = DiffLine("ctx", raw[1:], old=old, new=new)
            old += 1
            new += 1
        if len(diff.lines) < MAX_DIFF_LINES:
            diff.lines.append(line)
        else:
            diff.truncated = True
    return diff


def file_content(
    repo: GitRepo, sha: str, path: str, limit: int | None = MAX_FILE_BYTES
) -> tuple[str, bool]:
    """A file as it was in a snapshot: (text, truncated). ``limit=None``: never cut."""
    result = repo.run("cat-file", "blob", f"{sha}:{path}", check=False)
    if result.returncode != 0:
        raise NotFound(path)
    text = result.stdout
    if limit is not None and len(text) > limit:
        return text[:limit], True
    return text, False


NOTES_REF = "refs/notes/homerewind"
MAX_NOTE_CHARS = 500
_NOTE_UNSAFE_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_note(text: str) -> str:
    """A note as stored: no control characters, normalised newlines, bounded length."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _NOTE_UNSAFE_RE.sub("", text).strip()
    return text[:MAX_NOTE_CHARS].strip()


def notes(repo: GitRepo, shas: list[str]) -> dict[str, str]:
    """Notes of the given snapshots (full shas), if any."""
    if not shas or not repo.has_commits():
        return {}
    listed = repo.run("notes", f"--ref={NOTES_REF}", "list", check=False)
    if listed.returncode != 0:
        return {}
    wanted = set(shas)
    found: dict[str, str] = {}
    for line in listed.stdout.splitlines():
        blob, _, commit = line.partition(" ")
        if commit in wanted:
            text = repo.run("cat-file", "blob", blob, check=False).stdout
            found[commit] = clean_note(text)
    return found


def set_note(repo: GitRepo, sha: str, text: str) -> None:
    """Attach a note to a snapshot; an empty text removes it."""
    text = clean_note(text)
    if text:
        repo.run("notes", f"--ref={NOTES_REF}", "add", "--force", "-m", text, sha)
    else:
        repo.run("notes", f"--ref={NOTES_REF}", "remove", "--ignore-missing", sha)


def tracked_files(repo: GitRepo) -> list[str]:
    """Files in the latest snapshot."""
    if not repo.has_commits():
        return []
    out = repo.run(*_GIT_OPTS, "ls-tree", "-r", "--name-only", "HEAD").stdout
    return sorted(line for line in out.splitlines() if line)
