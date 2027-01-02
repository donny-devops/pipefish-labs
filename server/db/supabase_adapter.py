"""Supabase adapter: PostgREST + the project's OpenAPI description.

Supabase does not expose raw SQL over PostgREST, so this adapter is
honest about the capability matrix: ``raw_sql`` is False, ``run_query``
raises CapabilityError, and reads go through ``select_table`` (PostgREST
query parameters, always bound as values, never interpolated into a URL
path). Table metadata comes from the PostgREST OpenAPI document. The
service-role key comes from the environment and fails closed when unset;
it bypasses RLS, so this adapter must stay server-side only.

Unit-tested with a mocked httpx transport - no live project was
available for Phase 1.
"""

from __future__ import annotations

import time
from typing import Any, Mapping

from ..errors import CapabilityError, ConfigError, NotFoundError
from .base import AdapterCapabilities, DatabaseAdapter, QueryResult, TableInfo


class SupabaseAdapter(DatabaseAdapter):
    capabilities = AdapterCapabilities(
        backend="supabase", raw_sql=False, admin_sql=False, transactions=False,
        parameterized="http",
        notes="PostgREST only; raw SQL is not available - use select_table()",
    )

    def __init__(self, url: str, service_role_key: str, *, client: Any = None,
                 **kwargs: Any) -> None:
        super().__init__(**kwargs)
        if not url:
            raise ConfigError("Supabase URL is required (PF_SUPABASE_URL)")
        if not service_role_key:
            raise ConfigError(
                "Supabase service-role key is required (PF_SUPABASE_SERVICE_ROLE_KEY); "
                "refusing to run without it"
            )
        self.base_url = url.rstrip("/")
        self._key = service_role_key
        self._client = client

    def connect(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(
                base_url=f"{self.base_url}/rest/v1/",
                headers={
                    "apikey": self._key,
                    "Authorization": f"Bearer {self._key}",
                    "Accept": "application/json",
                },
                timeout=self.timeout_seconds,
            )
        return self._client

    def _execute(self, sql, params, *, admin):
        raise CapabilityError(
            "Supabase/PostgREST does not expose raw SQL; use select_table() for reads"
        )

    def health(self) -> dict[str, Any]:
        started = time.monotonic()
        try:
            response = self.connect().get("")
            ok = response.status_code < 500
            error = None if ok else f"HTTP {response.status_code}"
        except Exception as exc:  # health must never raise
            ok, error = False, str(exc)
        return {
            "backend": "supabase", "ok": ok, "read_only": self.read_only,
            "duration_ms": round((time.monotonic() - started) * 1000, 3), "error": error,
        }

    def _openapi(self) -> dict[str, Any]:
        response = self.connect().get("", headers={"Accept": "application/openapi+json"})
        response.raise_for_status()
        return response.json()

    def list_tables(self) -> list[str]:
        spec = self._openapi()
        return sorted(
            path.strip("/") for path in spec.get("paths", {}) if path.startswith("/")
        )

    def describe_table(self, table: str) -> TableInfo:
        spec = self._openapi()
        definitions = spec.get("definitions", {})
        if table not in definitions:
            raise NotFoundError(f"table not found: {table}")
        properties = definitions[table].get("properties", {})
        required = set(definitions[table].get("required", []))
        columns = [
            {
                "name": name, "type": prop.get("format") or prop.get("type", ""),
                "nullable": name not in required, "primary_key": False,
                "default": prop.get("default"),
            }
            for name, prop in properties.items()
        ]
        return TableInfo(name=table, columns=columns)

    def select_table(self, table: str, *, select: str = "*",
                     filters: Mapping[str, str] | None = None,
                     limit: int | None = None) -> QueryResult:
        """Read rows via PostgREST. Filter values are URL parameters."""
        if table not in self.list_tables():
            raise NotFoundError(f"table not found: {table}")
        params: dict[str, str] = {"select": select}
        if filters:
            params.update(filters)
        cap = self.row_cap if limit is None else min(limit, self.row_cap)
        params["limit"] = str(cap + 1)
        response = self.connect().get(table, params=params)
        response.raise_for_status()
        data = response.json()
        truncated = len(data) > cap
        rows = data[:cap]
        columns = list(rows[0].keys()) if rows else []
        return QueryResult(columns=columns, rows=rows,
                           row_count=len(rows), truncated=truncated)
