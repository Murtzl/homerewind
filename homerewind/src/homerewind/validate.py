"""Parse checks run before a file is committed.

A file that does not parse is most likely being written by Home Assistant at
this very moment, or is broken. Either way it is skipped for this snapshot and
the previously committed version stays in the repository.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath

import yaml


class _HALoader(yaml.SafeLoader):
    """SafeLoader that accepts Home Assistant's custom tags (!include, !secret, ...)."""


def _construct_tagged(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node) -> object:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)


_HALoader.add_multi_constructor("!", _construct_tagged)


class ParseError(ValueError):
    """Raised when a file's content cannot be parsed."""


def check_parses(rel_path: str, content: bytes) -> None:
    """Raise ParseError if content is not valid for its file type.

    ``*.yaml``/``*.yml`` files must be valid YAML; files without a suffix
    (Home Assistant's ``.storage`` files) and ``*.json`` must be valid JSON.
    """
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as err:
        raise ParseError(f"not valid UTF-8: {err}") from err

    suffix = PurePosixPath(rel_path).suffix.lower()
    if suffix in {".yaml", ".yml"}:
        try:
            yaml.load(text, Loader=_HALoader)  # noqa: S506 - SafeLoader subclass
        except yaml.YAMLError as err:
            raise ParseError(f"invalid YAML: {_first_line(err)}") from err
    else:
        try:
            json.loads(text)
        except json.JSONDecodeError as err:
            raise ParseError(f"invalid JSON: {err}") from err


def _first_line(err: Exception) -> str:
    return str(err).strip().splitlines()[0] if str(err).strip() else type(err).__name__
