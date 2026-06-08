"""SQL canonicalization + SHA computation for the approval SHA pin.

The contract: same logical SQL → same SHA, no matter who runs it, on which
machine, with which line endings. Two different SQL strings → different SHAs.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_WHITESPACE_RUN = re.compile(r"[ \t]+")


def canonicalize_sql(sql: str) -> str:
    """Normalize a SQL string for hashing.

    Rules:
        1. Normalize line endings to \\n
        2. Strip trailing whitespace from each line
        3. Strip leading and trailing blank lines from the whole string
        4. Collapse runs of internal whitespace within a line to a single space
           (but ONLY on lines without quotes — to preserve literal whitespace
           inside string literals)
        5. Preserve comments, case, and identifier formatting
    """
    if not isinstance(sql, str):
        raise TypeError(f"sql must be str, got {type(sql).__name__}")

    sql = sql.replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for line in sql.split("\n"):
        if "'" not in line and '"' not in line:
            line = _WHITESPACE_RUN.sub(" ", line)
        lines.append(line.rstrip())
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def sql_sha256(sql: str) -> str:
    """Canonicalize and SHA-256-hash a SQL string. Returns lowercase hex."""
    canonical = canonicalize_sql(sql)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def plan_sha256(plan: Any) -> str:
    """Hash the structural plan (a dict/list tree from the planner output).

    Uses JSON with sorted keys for determinism. Catches reorderings,
    additions, and removals of phases/steps that wouldn't show up in the
    flat SQL hash.
    """
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
