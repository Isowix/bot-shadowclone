# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Missing-evidence token list (approved 2026-12-04).

Closed list: exit, status, completion, completion_marker, log. Aliases:
exit_code and exit-code -> exit; completion-marker -> completion_marker.
Tokens are lowercased. completion and completion_marker are two tokens.
Unknown names are kept, lowercased, and treated as declared-missing.
The parser (extract.py) uses this list.
"""

from __future__ import annotations

import re

MISSING_TOKENS = ("exit", "status", "completion", "completion_marker", "log")
_ALIASES = {"exit_code": "exit", "exit-code": "exit", "completion-marker": "completion_marker"}
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def canonical_missing_token(name: str) -> tuple[str, bool]:
    """Return (canonical token, known). Unknown names are kept, lowercased."""
    if not isinstance(name, str) or _NAME.fullmatch(name) is None:
        raise ValueError("token must match [A-Za-z0-9_-]+")
    lowered = name.lower()
    token = _ALIASES.get(lowered, lowered)
    return token, token in MISSING_TOKENS
