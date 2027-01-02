"""Statement classification for the read-only query path.

The classifier is deliberately conservative: a statement is read-only only
if, after stripping comments and string literals, it is a single statement
whose first keyword is SELECT, WITH (ending in a SELECT), EXPLAIN, PRAGMA
(read forms), SHOW, or DESCRIBE. Anything else - including data-modifying
CTEs (``WITH ... DELETE``), ``SELECT ... INTO``, and multi-statement
input - is rejected at this layer.
"""

from __future__ import annotations

import re

from ..errors import QueryRejectedError

_READ_STARTERS = {"SELECT", "EXPLAIN", "SHOW", "DESCRIBE", "DESC"}
_FORBIDDEN_ANYWHERE = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE",
    "GRANT", "REVOKE", "COPY", "CALL", "EXECUTE", "VACUUM", "ATTACH",
    "DETACH", "REPLACE", "MERGE", "INTO",
}
_PRAGMA_WRITE = {"journal_mode", "user_version", "application_id", "schema_version"}


def _strip_literals_and_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sql = re.sub(r'"(?:[^"]|"")*"', '""', sql)
    return sql


def assert_read_only(sql: str) -> None:
    """Raise QueryRejectedError unless ``sql`` is a single read statement."""
    cleaned = _strip_literals_and_comments(sql).strip()
    if not cleaned:
        raise QueryRejectedError("empty statement")
    statements = [s for s in cleaned.split(";") if s.strip()]
    if len(statements) != 1:
        raise QueryRejectedError("multiple statements are not allowed on the query path")
    tokens = re.findall(r"[A-Za-z_]+", cleaned.upper())
    if not tokens:
        raise QueryRejectedError("unparseable statement")
    first = tokens[0]
    if first == "PRAGMA":
        name = tokens[1].lower() if len(tokens) > 1 else ""
        if name in _PRAGMA_WRITE or "=" in cleaned:
            raise QueryRejectedError(f"PRAGMA {name} is a write operation")
        return
    if first == "WITH":
        if any(tok in _FORBIDDEN_ANYWHERE for tok in tokens):
            raise QueryRejectedError("data-modifying CTE is not a read")
        if "SELECT" not in tokens:
            raise QueryRejectedError("CTE without SELECT is not a read")
        return
    if first not in _READ_STARTERS:
        raise QueryRejectedError(f"{first} is not allowed on the read-only query path")
    if first == "SELECT" and "INTO" in tokens:
        raise QueryRejectedError("SELECT ... INTO writes data and is not a read")
