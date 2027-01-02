"""PostgreSQL adapter (psycopg 3) and the CockroachDB variant.

CockroachDB speaks the PostgreSQL wire protocol, so it reuses this driver
with its own configuration validation and capability notes. Unit-tested
with mocked transports only - no live server was available for Phase 1.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from ..errors import ConfigError, NotFoundError
from .base import AdapterCapabilities, DatabaseAdapter, QueryResult, TableInfo
from .identifiers import validate_identifier


class PostgresAdapter(DatabaseAdapter):
    capabilities = AdapterCapabilities(
        backend="postgresql", parameterized="format",
        notes="psycopg 3; statement_timeout is set per connection",
    )

    def __init__(self, dsn: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not dsn:
            raise ConfigError("PostgreSQL DSN is required")
        self.dsn = dsn
        self._conn: Any = None

    def connect(self) -> Any:
        if self._conn is None or self._conn.closed:
            import psycopg
            from psycopg.rows import dict_row

            self._conn = psycopg.connect(
                self.dsn, row_factory=dict_row,
                connect_timeout=int(self.timeout_seconds),
                options=f"-c statement_timeout={int(self.timeout_seconds * 1000)}",
            )
            if self.read_only:
                self._conn.read_only = True
        return self._conn

    def _execute(self, sql, params, *, admin):
        conn = self.connect()
        with conn.cursor() as cursor:
            cursor.execute(sql, tuple(params) if params else None)
            if cursor.description is None:
                if admin:
                    conn.commit()
                return QueryResult(columns=[], rows=[], row_count=0)
            columns = [d[0] for d in cursor.description]
            fetched = cursor.fetchmany(self.row_cap + 1)
            truncated = len(fetched) > self.row_cap
            rows = [dict(row) for row in fetched[: self.row_cap]]
            return QueryResult(columns=columns, rows=rows,
                               row_count=len(rows), truncated=truncated)

    def list_tables(self) -> list[str]:
        result = self._execute(
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name",
            None, admin=False,
        )
        return [row["name"] for row in result.rows]

    def describe_table(self, table: str) -> TableInfo:
        # Every value in the query below - the schema and the table
        # name alike - is bound as a parameter; nothing is interpolated
        # into the SQL text. The name is additionally validated as a
        # strict identifier first (identifiers.py), as defense in depth:
        # a malformed name is rejected before any query runs.
        validate_identifier(table, what="table name")
        if table not in self.list_tables():
            raise NotFoundError(f"table not found: {table}")
        result = self._execute(
            "SELECT column_name AS name, data_type AS type, is_nullable AS nullable, "
            "column_default AS default FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
            ["public", table], admin=False,
        )
        columns = [
            {"name": row["name"], "type": row["type"],
             "nullable": row["nullable"] == "YES", "primary_key": False,
             "default": row["default"]}
            for row in result.rows
        ]
        return TableInfo(name=table, columns=columns)


class CockroachDBAdapter(PostgresAdapter):
    """CockroachDB: PostgreSQL wire protocol via psycopg, own validation.

    Differences that matter here: statement_timeout is set with SET rather
    than startup options, isolation is serializable by default, and
    several PostgreSQL extensions are absent - so migrations must stay
    within the portable subset.
    """

    capabilities = AdapterCapabilities(
        backend="cockroachdb", parameterized="format",
        notes="psycopg over the PG wire protocol; portable-SQL migrations only",
    )

    def __init__(self, dsn: str, **kwargs: Any) -> None:
        parsed = urlparse(dsn.replace("cockroachdb://", "postgresql://", 1))
        if parsed.scheme not in ("postgres", "postgresql", "cockroachdb"):
            raise ConfigError("CockroachDB DSN must use the postgresql:// scheme")
        if not parsed.hostname:
            raise ConfigError("CockroachDB DSN must name a host")
        if not parsed.path or parsed.path == "/":
            raise ConfigError("CockroachDB DSN must name a database")
        if not parsed.username:
            raise ConfigError("CockroachDB DSN must name a user")
        super().__init__(dsn, **kwargs)

    def connect(self) -> Any:
        if self._conn is None or self._conn.closed:
            import psycopg
            from psycopg.rows import dict_row

            self._conn = psycopg.connect(
                self.dsn, row_factory=dict_row,
                connect_timeout=int(self.timeout_seconds),
            )
            with self._conn.cursor() as cursor:
                cursor.execute(
                    "SET statement_timeout = %s", (f"{int(self.timeout_seconds * 1000)}ms",)
                )
            if self.read_only:
                self._conn.read_only = True
        return self._conn
