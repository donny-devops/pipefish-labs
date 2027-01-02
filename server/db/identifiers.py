"""Validation and quoting for SQL identifiers (table / column names).

Values can always be bound as driver parameters, but SQL has no parameter
syntax for identifiers: a table name inside ``PRAGMA table_info(...)`` or a
``DESCRIBE``-style statement can only appear as literal SQL text. The one
safe way to put a caller-supplied identifier into SQL text is to prove it
matches a strict identifier grammar and then quote it - in that order.

The grammar here is ``part`` or ``schema.part`` where each part matches
``[A-Za-z_][A-Za-z0-9_]*`` (checked with ``re.fullmatch`` so nothing can
trail the match). Anything else - quotes, semicolons, spaces, comment
markers, empty parts, more than one dot - is rejected with
QueryRejectedError before any SQL is built or executed. Because the
accepted character set contains no quote character, the quoted form is
safe for every backend: the identifier can never terminate its own quotes.
"""

from __future__ import annotations

import re

from ..errors import QueryRejectedError

_IDENTIFIER_PART = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def validate_identifier(name: str, *, what: str = "identifier") -> str:
    """Return ``name`` unchanged if it is a safe SQL identifier.

    Accepts a bare identifier (``widgets``) or a schema-qualified pair
    (``public.widgets``). Raises QueryRejectedError for anything else.
    """
    if not isinstance(name, str) or not name:
        raise QueryRejectedError(f"invalid {what}: {name!r}")
    parts = name.split(".")
    if len(parts) > 2 or any(
        _IDENTIFIER_PART.fullmatch(part) is None for part in parts
    ):
        raise QueryRejectedError(f"invalid {what}: {name!r}")
    return name


def quote_identifier(name: str, *, quote: str = '"', what: str = "identifier") -> str:
    """Validate ``name`` and return it quoted for interpolation into SQL.

    Double quotes are the SQL-standard identifier quote (PostgreSQL,
    CockroachDB, SQLite, DuckDB, and SQLAlchemy ``text()`` against those
    backends); pass ``quote="`"` `` for MySQL-style backends. Validation
    runs first and guarantees the name contains no quote character, so
    the quoting cannot be escaped out of.
    """
    validate_identifier(name, what=what)
    return ".".join(f"{quote}{part}{quote}" for part in name.split("."))
