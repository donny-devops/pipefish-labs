"""SQLAlchemy adapter: one engine fronting any SQLAlchemy URL.

Useful for backends without a dedicated adapter here (MySQL, MariaDB,
MSSQL, Oracle, ...) and for pointing the same code at SQLite/PostgreSQL
in tests. Parameters are bound with SQLAlchemy's ``text()`` named
parameters - callers pass a mapping and use ``:name`` placeholders.
``describe_table`` builds no SQL at all: it goes through SQLAlchemy's
inspector API, which takes the table name as data. The name is still
validated by ``identifiers.py`` first, so a malformed name is rejected
before a connection is even opened. Unit-tested against a real
in-memory SQLite engine.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..errors import ConfigError, NotFoundError
from .base import AdapterCapabilities, DatabaseAdapter, QueryResult, TableInfo
from .identifiers import validate_identifier


class SQLAlchemyAdapter(DatabaseAdapter):
    capabilities = AdapterCapabilities(
        backend="sqlalchemy", parameterized="named",
        notes="engine-based; SQL uses :named placeholders with a mapping of params",
    )

    def __init__(self, url: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not url:
            raise ConfigError("SQLAlchemy URL is required")
        self.url = url
        self._engine: Any = None

    def connect(self) -> Any:
        if self._engine is None:
            from sqlalchemy import create_engine

            self._engine = create_engine(
                self.url, connect_args={"timeout": self.timeout_seconds}
                if self.url.startswith("sqlite") else {},
                pool_pre_ping=True,
            )
        return self._engine

    def _execute(self, sql, params, *, admin):
        from sqlalchemy import text

        engine = self.connect()
        bound: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
        if params and not isinstance(params, Mapping):
            raise ConfigError("SQLAlchemy adapter takes named params as a mapping")
        with engine.connect() as conn:
            result = conn.execute(text(sql), dict(bound))
            if result.returns_rows:
                columns = list(result.keys())
                fetched = result.fetchmany(self.row_cap + 1)
                truncated = len(fetched) > self.row_cap
                rows = [dict(zip(columns, row)) for row in fetched[: self.row_cap]]
                return QueryResult(columns=columns, rows=rows,
                                   row_count=len(rows), truncated=truncated)
            if admin:
                conn.commit()
            return QueryResult(columns=[], rows=[], row_count=0)

    def list_tables(self) -> list[str]:
        from sqlalchemy import inspect

        return sorted(inspect(self.connect()).get_table_names())

    def describe_table(self, table: str) -> TableInfo:
        from sqlalchemy import inspect

        # The inspector API takes the name as data, but the layer's
        # contract is uniform: identifiers are validated against the
        # strict grammar in identifiers.py before any use, so a
        # malformed name is rejected before a connection is even opened.
        validate_identifier(table, what="table name")
        inspector = inspect(self.connect())
        if table not in inspector.get_table_names():
            raise NotFoundError(f"table not found: {table}")
        pk = set(inspector.get_pk_constraint(table).get("constrained_columns") or [])
        columns = [
            {
                "name": col["name"], "type": str(col["type"]),
                "nullable": bool(col["nullable"]),
                "primary_key": col["name"] in pk,
                "default": str(col["default"]) if col.get("default") is not None else None,
            }
            for col in inspector.get_columns(table)
        ]
        return TableInfo(name=table, columns=columns)
