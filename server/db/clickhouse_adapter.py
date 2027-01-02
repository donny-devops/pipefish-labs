"""ClickHouse adapter over the HTTP interface (httpx).

Why HTTP instead of clickhouse-connect's native protocol: the native
driver is one more heavy dependency and one more port to secure, while
the HTTP interface is ClickHouse's documented remote boundary, works
through the same TLS/proxy posture as the Supabase adapter, and supports
server-side parameter binding via ``param_<name>`` query parameters with
``{name:Type}`` placeholders in the SQL - values are never interpolated
into the statement text. The trade-off (no session state, no native
columnar blocks) is acceptable for an administration/read surface.

Unit-tested with a mocked httpx transport - no live server was available
for Phase 1.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..errors import ConfigError, NotFoundError
from .base import AdapterCapabilities, DatabaseAdapter, QueryResult, TableInfo


class ClickHouseAdapter(DatabaseAdapter):
    capabilities = AdapterCapabilities(
        backend="clickhouse", parameterized="http", transactions=False,
        notes="HTTP interface; {name:Type} placeholders bound via param_<name>",
    )

    def __init__(self, url: str, *, database: str = "default", username: str = "default",
                 password: str = "", client: Any = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not url:
            raise ConfigError("ClickHouse URL is required (PF_CLICKHOUSE_URL)")
        self.base_url = url.rstrip("/")
        self.database = database
        self.username = username
        self._password = password
        self._client = client

    def connect(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(
                base_url=self.base_url,
                auth=(self.username, self._password) if self.username else None,
                timeout=self.timeout_seconds,
            )
        return self._client

    def _post(self, sql: str, params: Mapping[str, Any] | None) -> Any:
        query_params: dict[str, str] = {"database": self.database}
        if params:
            for name, value in params.items():
                query_params[f"param_{name}"] = str(value)
        body = f"{sql} FORMAT JSON".encode("utf-8")
        return self.connect().post("/", params=query_params, content=body)

    def _execute(self, sql, params, *, admin):
        bound = params if isinstance(params, Mapping) else None
        if params and not isinstance(params, Mapping):
            raise ConfigError("ClickHouse adapter takes named params as a mapping")
        response = self._post(sql, bound)
        response.raise_for_status()
        if not response.content:
            return QueryResult(columns=[], rows=[], row_count=0)
        payload = response.json()
        columns = [meta["name"] for meta in payload.get("meta", [])]
        rows = payload.get("data", [])[: self.row_cap + 1]
        truncated = len(rows) > self.row_cap
        rows = rows[: self.row_cap]
        return QueryResult(columns=columns, rows=rows,
                           row_count=len(rows), truncated=truncated)

    def list_tables(self) -> list[str]:
        result = self._execute(
            "SELECT name FROM system.tables WHERE database = {db:String}",
            {"db": self.database}, admin=False,
        )
        return [row["name"] for row in result.rows]

    def describe_table(self, table: str) -> TableInfo:
        if table not in self.list_tables():
            raise NotFoundError(f"table not found: {table}")
        result = self._execute(
            "SELECT name, type FROM system.columns "
            "WHERE database = {db:String} AND table = {tbl:String}",
            {"db": self.database, "tbl": table}, admin=False,
        )
        columns = [
            {"name": row["name"], "type": row["type"], "nullable": False,
             "primary_key": False, "default": None}
            for row in result.rows
        ]
        return TableInfo(name=table, columns=columns)
