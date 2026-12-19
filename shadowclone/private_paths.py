# Licensed under the Apache License, Version 2.0. See LICENSE.

"""Shared private-path rule (contract redaction.v1, section private_paths).

One implementation, byte-identical in agent-reinstantiation (tools/) and
ShadowClone (shadowclone/). The leak guard, the contract check and
ShadowClone's bundle list all ask this module whether a path is private.
A private path is refused whatever the file contains.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REQUIRED_KEYS = ("components", "name_prefixes", "name_contains", "refuse_parent_traversal")

# Invisible format characters (zero-width, joiners, bidi controls, soft hyphen, BOM) are dropped before matching.
_INVISIBLE = re.compile("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
# Fullwidth ASCII (U+FF01..U+FF5E) folds to ASCII, so a lookalike name still matches.
_FULLWIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}


def _fold(part: str) -> str:
    """Case-fold one path component the way the target file systems compare names.

    Windows drops trailing dots and spaces, so "private." and "private " name
    the same folder as "private"; those are stripped too.
    """
    folded = _INVISIBLE.sub("", part).translate(_FULLWIDTH).casefold()
    stripped = folded.rstrip(". ")
    return stripped if stripped else folded


def load_rules(root: Path) -> dict:
    """Read private_paths from <root>/contracts/redaction.v1.json and check its shape."""
    doc = json.loads((root / "contracts" / "redaction.v1.json").read_text(encoding="utf-8"))
    return check_rules(doc["private_paths"])


def check_rules(rules: dict) -> dict:
    if not isinstance(rules, dict) or any(key not in rules for key in REQUIRED_KEYS):
        raise ValueError("private_paths needs " + ", ".join(REQUIRED_KEYS))
    for key in ("components", "name_prefixes", "name_contains"):
        values = rules[key]
        if not isinstance(values, list) or not values or not all(isinstance(v, str) and v and v == v.casefold() for v in values):
            raise ValueError(f"private_paths.{key} must be a non-empty list of lowercase strings")
    if rules["refuse_parent_traversal"] is not True:
        raise ValueError("private_paths.refuse_parent_traversal must be true")
    return rules


def is_private_path(relative: str, rules: dict) -> bool:
    """True for a path under a private component or named like a private file. '..' is refused outright."""
    raw = relative.replace("\\", "/").split("/")
    if rules["refuse_parent_traversal"] and any(_INVISIBLE.sub("", part).translate(_FULLWIDTH).strip() == ".." for part in raw):
        return True
    parts = [_fold(part) for part in raw if part not in ("", ".")]
    if not parts:
        return False
    if any(part in rules["components"] for part in parts):
        return True
    name = parts[-1]
    return any(name.startswith(p) for p in rules["name_prefixes"]) or any(c in name for c in rules["name_contains"])
