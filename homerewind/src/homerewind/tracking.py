"""Which files HomeRewind tracks, and which it must never track.

The denylist is hard-coded on purpose: it is a safety net, not a preference,
so it cannot be changed through add-on options. Users can add their own YAML
files (``extra`` patterns, e.g. ``packages/*.yaml``), but the denylist and the
credential scan still apply to them.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

# Glob patterns, relative to the Home Assistant config directory.
TRACKED_PATTERNS: tuple[str, ...] = (
    "automations.yaml",
    "scripts.yaml",
    "scenes.yaml",
    ".storage/lovelace*",
    # UI-managed helpers
    ".storage/counter",
    ".storage/input_boolean",
    ".storage/input_button",
    ".storage/input_datetime",
    ".storage/input_number",
    ".storage/input_select",
    ".storage/input_text",
    ".storage/schedule",
    ".storage/timer",
    # Registries: what areas, floors, labels, categories, devices and
    # entities exist and how they are named and assigned.
    ".storage/core.area_registry",
    ".storage/core.category_registry",
    ".storage/core.device_registry",
    ".storage/core.entity_registry",
    ".storage/core.floor_registry",
    ".storage/core.label_registry",
    # Zones and persons created in the UI.
    ".storage/person",
    ".storage/zone",
)

# Extra patterns may only name YAML files outside hidden folders.
_EXTRA_SUFFIXES = (".yaml", ".yml")
MAX_EXTRA_PATTERNS = 20

# Paths that are NEVER tracked, whatever TRACKED_PATTERNS says.
# Matched against the relative path and against the bare file name.
DENYLIST_PATTERNS: tuple[str, ...] = (
    "secrets.yaml",
    "*/secrets.yaml",
    ".storage/auth*",
    ".storage/onboarding",
    ".storage/cloud",
    ".storage/cloud.*",
    "*.pem",
    "*.key",
)

# Key names whose values are credentials. A key matches if it ends with one
# of these words, e.g. ``access_token``, ``mqtt_password``, ``client_secret``.
_SENSITIVE_KEY = r"[A-Za-z0-9_-]*(?:token|password|passwd|secret|api_?key)"

# YAML (`key: value`) and JSON (`"key": value`) style assignments.
_KEY_VALUE_RE = re.compile(
    r"""["']?(?P<key>""" + _SENSITIVE_KEY + r""")["']?\s*:\s*(?P<value>[^\n,}]*)""",
    re.IGNORECASE,
)

# A JSON Web Token, the format of Home Assistant access tokens.
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")

# Values that are not credentials themselves.
_HARMLESS_VALUE_RE = re.compile(
    r"""^\s*(?:!secret\b.*|null|none|~|""|''|\{|\[|)\s*$""",
    re.IGNORECASE,
)


def _as_posix(rel_path: str | PurePosixPath) -> str:
    return PurePosixPath(rel_path).as_posix()


def is_denied(rel_path: str | PurePosixPath) -> bool:
    """Return True if a path must never be tracked."""
    posix = _as_posix(rel_path)
    name = PurePosixPath(posix).name
    return any(
        fnmatchcase(posix, pattern) or fnmatchcase(name, pattern) for pattern in DENYLIST_PATTERNS
    )


def validate_extra(pattern: str) -> str:
    """Check a user-supplied pattern; return it normalised or raise ValueError.

    Allowed: relative glob patterns for ``*.yaml``/``*.yml`` files, e.g.
    ``packages/*.yaml`` or ``packages/**/*.yaml``. Not allowed: absolute paths,
    ``..``, backslashes, and hidden files or folders (``.storage``, ``.git``).
    """
    value = pattern.strip()
    if not value or len(value) > 200:
        raise ValueError("pattern is empty or too long")
    if value.startswith("/") or "\\" in value or "\x00" in value:
        raise ValueError("pattern must be a relative path inside the config folder")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("pattern must not contain empty, '.' or '..' parts")
    if any(part.startswith(".") for part in parts):
        raise ValueError("hidden files and folders (like .storage) cannot be added")
    if not parts[-1].lower().endswith(_EXTRA_SUFFIXES) or "**" in parts[-1]:
        raise ValueError("pattern must end in a .yaml or .yml file name")
    return value


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """``*`` and ``?`` stay within one folder, ``**/`` spans any number of folders."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:[^/]+/)*")
            i += 3
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def matches_extra(rel_path: str, extra: tuple[str, ...]) -> bool:
    return any(_glob_regex(pattern).fullmatch(rel_path) for pattern in extra)


def is_tracked(rel_path: str | PurePosixPath, extra: tuple[str, ...] = ()) -> bool:
    """Return True if a path matches a tracked or extra pattern and is not denied."""
    posix = _as_posix(rel_path)
    if is_denied(posix):
        return False
    if any(fnmatchcase(posix, pattern) for pattern in TRACKED_PATTERNS):
        return True
    return bool(extra) and matches_extra(posix, extra)


def extra_watch_dirs(extra: tuple[str, ...]) -> tuple[set[str], set[str]]:
    """Folders to watch for extra patterns: (non-recursive, recursive), relative.

    A folder is the part of a pattern before its first wildcard. Patterns
    with a wildcard in a folder name, or ``**``, need a recursive watch.
    """
    flat: set[str] = set()
    deep: set[str] = set()
    for pattern in extra:
        parts = pattern.split("/")
        static: list[str] = []
        for part in parts[:-1]:
            if any(c in part for c in "*?["):
                break
            static.append(part)
        folder = "/".join(static)
        if len(static) == len(parts) - 1:
            flat.add(folder)
        else:
            deep.add(folder)
    return flat, deep


def find_secret(text: str) -> str | None:
    """Return a short description of the first credential found in text, or None.

    This check is deliberately coarse: a false positive only means a file is
    not versioned, a false negative means a credential ends up in git.
    """
    if _JWT_RE.search(text):
        return "JSON web token"
    for match in _KEY_VALUE_RE.finditer(text):
        value = match.group("value").strip()
        if _HARMLESS_VALUE_RE.match(value):
            continue
        return f"key '{match.group('key')}'"
    return None


def discover(source: Path, extra: tuple[str, ...] = ()) -> list[str]:
    """List tracked files in the source directory as sorted relative POSIX paths."""
    found: set[str] = set()
    for pattern in (*TRACKED_PATTERNS, *extra):
        for path in source.glob(pattern):
            if not path.is_file() or path.is_symlink():
                continue
            rel_path = path.relative_to(source)
            # Never follow a symlinked folder out of the config directory.
            if any((source / parent).is_symlink() for parent in rel_path.parents[:-1]):
                continue
            rel = rel_path.as_posix()
            if is_tracked(rel, extra):
                found.add(rel)
    return sorted(found)
