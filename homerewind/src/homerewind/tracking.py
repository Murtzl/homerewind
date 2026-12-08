"""Which files HomeRewind tracks, and which it must never track.

The denylist is hard-coded on purpose: it is a safety net, not a preference,
so it cannot be changed through add-on options.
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
)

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


def is_tracked(rel_path: str | PurePosixPath) -> bool:
    """Return True if a path matches a tracked pattern and is not denied."""
    posix = _as_posix(rel_path)
    if is_denied(posix):
        return False
    return any(fnmatchcase(posix, pattern) for pattern in TRACKED_PATTERNS)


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


def discover(source: Path) -> list[str]:
    """List tracked files in the source directory as sorted relative POSIX paths."""
    found: set[str] = set()
    for pattern in TRACKED_PATTERNS:
        for path in source.glob(pattern):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(source).as_posix()
            if is_tracked(rel):
                found.add(rel)
    return sorted(found)
