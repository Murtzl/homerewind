"""Restore single items (an automation, a script, a helper, a dashboard) from a snapshot.

The configuration folder stays read-only: every restore goes through Home
Assistant's own API, which validates the item, writes the file and reloads.

- automations.yaml, scripts.yaml, scenes.yaml: the config REST API
  (``/api/config/<domain>/config/<id>``), which creates or replaces the item
  under the same id.
- ``.storage/<helper>``: the helper's WebSocket ``<domain>/update`` command, or
  ``<domain>/create`` if the helper was deleted since.
- ``.storage/lovelace`` and ``.storage/lovelace.<id>``: ``lovelace/config/save``.

Nothing else can be restored. Items that use YAML tags such as ``!include`` or
``!secret`` cannot be sent through the API faithfully and are refused, and so
is anything that looks like it contains a credential.
"""

from __future__ import annotations

import difflib
import hashlib
import hmac
import json
import urllib.parse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from homerewind.haapi import HAClient
from homerewind.history import FileDiff, parse_diff
from homerewind.tracking import find_secret, is_denied, is_tracked

HELPER_DOMAINS = (
    "counter",
    "input_boolean",
    "input_button",
    "input_datetime",
    "input_number",
    "input_select",
    "input_text",
    "schedule",
    "timer",
)

_YAML_KINDS = {
    "automations.yaml": "automation",
    "scripts.yaml": "script",
    "scenes.yaml": "scene",
}

DEFAULT_DASHBOARD = "lovelace"


class RestoreError(ValueError):
    """Raised when an item cannot be restored; the message is shown to the user."""


@dataclass(frozen=True)
class Tagged:
    """A YAML value with a Home Assistant tag such as !include or !secret."""

    tag: str
    value: Any


class _TagLoader(yaml.SafeLoader):
    """SafeLoader that keeps Home Assistant's custom tags as Tagged values."""


def _construct_tagged(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node) -> Tagged:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return Tagged("!" + tag_suffix, value)


_TagLoader.add_multi_constructor("!", _construct_tagged)


class _Dumper(yaml.SafeDumper):
    pass


def _represent_tagged(dumper: yaml.SafeDumper, data: Tagged) -> yaml.Node:
    if isinstance(data.value, dict):
        return dumper.represent_mapping(data.tag, data.value)
    if isinstance(data.value, list):
        return dumper.represent_sequence(data.tag, data.value)
    return dumper.represent_scalar(data.tag, str(data.value))


_Dumper.add_representer(Tagged, _represent_tagged)


def _has_tags(value: Any) -> bool:
    if isinstance(value, Tagged):
        return True
    if isinstance(value, dict):
        return any(_has_tags(k) or _has_tags(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_tags(v) for v in value)
    return False


def to_yaml(value: Any) -> str:
    """Readable YAML for display and diffs."""
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    config: Any

    @property
    def tagged(self) -> bool:
        return _has_tags(self.config)

    @property
    def digest(self) -> str:
        return hashlib.sha256(_canonical(self.config).encode("utf-8")).hexdigest()

    @property
    def text(self) -> str:
        return to_yaml(self.config)


@dataclass(frozen=True)
class FileKind:
    kind: str  # "automation", "script", "scene", "helper" or "dashboard"
    domain: str  # API domain: automation, script, scene, input_boolean, lovelace, ...
    noun: str  # for the UI: "automation", "helper", "dashboard", ...


def file_kind(path: str) -> FileKind | None:
    """What a tracked file holds, or None if its items cannot be restored."""
    if is_denied(path) or not is_tracked(path):
        return None
    if path in _YAML_KINDS:
        kind = _YAML_KINDS[path]
        return FileKind(kind, kind, kind)
    posix = PurePosixPath(path)
    if posix.parent.as_posix() != ".storage":
        return None
    name = posix.name
    if name in HELPER_DOMAINS:
        return FileKind("helper", name, "helper")
    if name == DEFAULT_DASHBOARD or name.startswith(DEFAULT_DASHBOARD + "."):
        return FileKind("dashboard", "lovelace", "dashboard")
    return None


def parse_items(path: str, text: str | None) -> dict[str, Item]:
    """The restorable items of a file, by id. Raises RestoreError if unreadable."""
    kind = file_kind(path)
    if kind is None:
        raise RestoreError(f"{path} cannot be restored item by item.")
    if text is None or not text.strip():
        return {}
    try:
        if kind.kind in ("automation", "script", "scene"):
            data = yaml.load(text, Loader=_TagLoader)  # noqa: S506 - SafeLoader subclass
        else:
            data = json.loads(text)
    except (yaml.YAMLError, ValueError) as err:
        raise RestoreError(f"{path} could not be read.") from err

    items: dict[str, Item] = {}
    if kind.kind in ("automation", "scene"):
        for entry in data if isinstance(data, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str | int):
                item_id = str(entry["id"])
                name = entry.get("alias") or entry.get("name") or item_id
                items[item_id] = Item(item_id, str(name), entry)
    elif kind.kind == "script":
        for key, entry in (data if isinstance(data, dict) else {}).items():
            if isinstance(entry, dict):
                items[str(key)] = Item(str(key), str(entry.get("alias") or key), entry)
    elif kind.kind == "helper":
        entries = _get(data, "data", "items")
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                name = entry.get("name") or entry["id"]
                items[entry["id"]] = Item(entry["id"], str(name), entry)
    else:  # dashboard: the whole file is one item
        config = _get(data, "data", "config")
        if isinstance(config, dict):
            items["dashboard"] = Item("dashboard", _dashboard_name(path), config)
    return items


def _get(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _dashboard_name(path: str) -> str:
    name = PurePosixPath(path).name
    if name == DEFAULT_DASHBOARD:
        return "Default dashboard"
    return f"Dashboard {name.partition('.')[2]}"


def read_current(source: Path, path: str) -> str | None:
    """The file as it is now in the config folder, or None if it is missing."""
    target = source / path
    if target.is_symlink() or not target.is_file():
        return None
    try:
        return target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise RestoreError(f"{path} could not be read.") from err


@dataclass(frozen=True)
class ItemStatus:
    item: Item
    current: Item | None

    @property
    def state(self) -> str:
        if self.current is None:
            return "deleted"
        return "same" if self.current.digest == self.item.digest else "changed"

    @property
    def blocker(self) -> str | None:
        """Why this item cannot be restored, or None."""
        if self.item.tagged:
            return "uses !include, !secret or another YAML tag; restore it by hand"
        if find_secret(self.item.text) is not None:
            return "looks like it contains a credential"
        return None


def compare(old_items: dict[str, Item], current_items: dict[str, Item]) -> list[ItemStatus]:
    statuses = [ItemStatus(item, current_items.get(item_id)) for item_id, item in old_items.items()]
    order = {"changed": 0, "deleted": 1, "same": 2}
    return sorted(statuses, key=lambda s: (order[s.state], s.item.name.lower()))


def item_diff(status: ItemStatus, path: str) -> FileDiff:
    """What a restore would change: current version -> snapshot version."""
    before = status.current.text.splitlines() if status.current else []
    after = status.item.text.splitlines()
    patch = "\n".join(
        difflib.unified_diff(before, after, "now", "snapshot", n=100_000, lineterm="")
    )
    return parse_diff(path, patch)


def confirm_token(secret: bytes, sha: str, path: str, status: ItemStatus) -> str:
    """Binds a confirmation to the snapshot, the item and its current version.

    If the item changes after the preview was shown, the token no longer
    matches and the restore is refused. The secret is random per process, so
    another site cannot forge a valid confirmation.
    """
    current = status.current.digest if status.current else "absent"
    payload = _canonical([sha, path, status.item.id, current])
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _dashboard_url_path(source: Path, path: str) -> str | None:
    name = PurePosixPath(path).name
    if name == DEFAULT_DASHBOARD:
        return None
    dashboard_id = name.partition(".")[2]
    text = read_current(source, ".storage/lovelace_dashboards")
    try:
        entries = _get(json.loads(text or "{}"), "data", "items")
    except ValueError:
        entries = None
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("id") == dashboard_id and entry.get("url_path"):
            return str(entry["url_path"])
    raise RestoreError(f"The dashboard {dashboard_id!r} no longer exists in Home Assistant.")


def restore_item(client: HAClient, source: Path, path: str, status: ItemStatus) -> None:
    """Send the snapshot version of one item to Home Assistant."""
    kind = file_kind(path)
    if kind is None:
        raise RestoreError(f"{path} cannot be restored item by item.")
    blocker = status.blocker
    if blocker is not None:
        raise RestoreError(f"{status.item.name} {blocker}.")
    # A JSON round trip turns YAML dates and the like into plain values.
    config = json.loads(_canonical(status.item.config))
    item_id = status.item.id

    if kind.kind in ("automation", "script", "scene"):
        key = urllib.parse.quote(item_id, safe="")
        client.post(f"config/{kind.domain}/config/{key}", config)
    elif kind.kind == "helper":
        fields = {k: v for k, v in config.items() if k != "id"}
        if status.current is None:
            client.ws_command({"type": f"{kind.domain}/create", **fields})
        else:
            client.ws_command(
                {"type": f"{kind.domain}/update", f"{kind.domain}_id": item_id, **fields}
            )
    else:
        client.ws_command(
            {
                "type": "lovelace/config/save",
                "url_path": _dashboard_url_path(source, path),
                "config": config,
            }
        )
