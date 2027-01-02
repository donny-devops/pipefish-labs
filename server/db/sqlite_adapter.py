"""SQLite adapter (stdlib sqlite3). Live-verified locally."""

from __future__ import annotations

import sqlite3
from typing import Any

from ..errors import NotFoundError
from .base import AdapterCapabilities, DatabaseAdapter, QueryResult, TableInfo, rows_from_cursor
from .identifiers import quote_identifier


class SQLiteAdapter(DatabaseAdapter):
    capabilities = AdapterCapabilities(
        backend="sqlite", parameterized="qmark",
        notes="stdlib driver; mode=ro URI is used for read-only adapters",
    )

    def __init__(self, path: str = ":memory:", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.path = path
        self._conn: sqlite3.Connection | None = None

    def connect(self) -> sqlite3.Connection:
        if self._conn is None:
            if self.read_only and self.path not in (":memory:", ""):
                uri = f"file:{self.path}?mode=ro"
                self._conn = sqlite3.connect(uri, uri=True, timeout=self.timeout_seconds,
                                       check_same_thread=False)
            else:
                self._conn = sqlite3.connect(self.path, timeout=self.timeout_seconds,
                                       check_same_thread=False)
            self._conn.execute(f"PRAGMA busy_timeout = {int(self.timeout_seconds * 1000)}")
        return self._conn

    def _execute(self, sql, params, *, admin):
        conn = self.connect()
        cursor = conn.execute(sql, tuple(params) if params else ())
        if cursor.description is None:
            if admin:
                conn.commit()
            return QueryResult(columns=[], rows=[], row_count=0)
        return rows_from_cursor(cursor, self.row_cap)

    def list_tables(self) -> list[str]:
        result = self._execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name",
            None, admin=False,
        )
        return [row["name"] for row in result.rows]

    def describe_table(self, table: str) -> TableInfo:
        # PRAGMA accepts no bound parameter for the table name, so the
        # identifier is validated against a strict grammar and quoted
        # before it enters the SQL text (see identifiers.py). A malformed
        # name is rejected before the existence check - and before any
        # query runs at all.
        quoted = quote_identifier(table, what="table name")
        if table not in self.list_tables():
            raise NotFoundError(f"table not found: {table}")
        result = self._execute(f"PRAGMA table_info({quoted})", None, admin=False)
        columns = [
            {
                "name": row["name"], "type": row["type"],
                "nullable": not row["notnull"], "primary_key": bool(row["pk"]),
                "default": row["dflt_value"],
            }
            for row in result.rows
        ]
        return TableInfo(name=table, columns=columns)
