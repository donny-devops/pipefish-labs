"""DuckDB adapter (duckdb). Live-verified locally."""

from __future__ import annotations

from typing import Any

from ..errors import NotFoundError
from .base import AdapterCapabilities, DatabaseAdapter, QueryResult, TableInfo, rows_from_cursor


class DuckDBAdapter(DatabaseAdapter):
    capabilities = AdapterCapabilities(
        backend="duckdb", parameterized="qmark",
        notes="embedded OLAP; read_only=True opens the file read-only at the driver level too",
    )

    def __init__(self, path: str = ":memory:", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.path = path
        self._conn: Any = None

    def connect(self) -> Any:
        if self._conn is None:
            import duckdb

            if self.read_only and self.path != ":memory:":
                self._conn = duckdb.connect(self.path, read_only=True)
            else:
                self._conn = duckdb.connect(self.path)
        return self._conn

    def _execute(self, sql, params, *, admin):
        conn = self.connect()
        cursor = conn.execute(sql, list(params) if params else None)
        if cursor.description is None:
            return QueryResult(columns=[], rows=[], row_count=0)
        return rows_from_cursor(cursor, self.row_cap)

    def list_tables(self) -> list[str]:
        result = self._execute(
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = 'main' ORDER BY table_name",
            None, admin=False,
        )
        return [row["name"] for row in result.rows]

    def describe_table(self, table: str) -> TableInfo:
        if table not in self.list_tables():
            raise NotFoundError(f"table not found: {table}")
        result = self._execute(
            "SELECT column_name AS name, data_type AS type, is_nullable AS nullable "
            "FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
            [table], admin=False,
        )
        columns = [
            {"name": row["name"], "type": row["type"],
             "nullable": row["nullable"] == "YES", "primary_key": False, "default": None}
            for row in result.rows
        ]
        return TableInfo(name=table, columns=columns)
