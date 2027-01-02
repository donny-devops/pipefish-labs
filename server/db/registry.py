"""Build the adapter registry from environment variables only.

Recognized variables (all optional; a backend is registered only when
its required values are present, and a half-configured backend is a
ConfigError rather than a silent skip):

- PF_DB_SQLITE_PATH, PF_DB_DUCKDB_PATH
- PF_PG_DSN (PostgreSQL), PF_COCKROACH_DSN (CockroachDB)
- PF_SQLALCHEMY_URL
- PF_SUPABASE_URL + PF_SUPABASE_SERVICE_ROLE_KEY (both or neither)
- PF_CLICKHOUSE_URL (+ PF_CLICKHOUSE_DATABASE/USER/PASSWORD)

Registered adapters are read-only. Admin work (migrations) constructs
its own adapter with ``read_only=False`` - see migrations.py.
"""

from __future__ import annotations

import os
from typing import Mapping

from ..errors import ConfigError
from .base import DatabaseAdapter


def build_registry(environ: Mapping[str, str] | None = None) -> dict[str, DatabaseAdapter]:
    env = dict(os.environ if environ is None else environ)
    registry: dict[str, DatabaseAdapter] = {}

    if env.get("PF_DB_SQLITE_PATH"):
        from .sqlite_adapter import SQLiteAdapter

        registry["sqlite"] = SQLiteAdapter(env["PF_DB_SQLITE_PATH"])
    if env.get("PF_DB_DUCKDB_PATH"):
        from .duckdb_adapter import DuckDBAdapter

        registry["duckdb"] = DuckDBAdapter(env["PF_DB_DUCKDB_PATH"])
    if env.get("PF_PG_DSN"):
        from .postgres_adapter import PostgresAdapter

        registry["postgres"] = PostgresAdapter(env["PF_PG_DSN"])
    if env.get("PF_COCKROACH_DSN"):
        from .postgres_adapter import CockroachDBAdapter

        registry["cockroachdb"] = CockroachDBAdapter(env["PF_COCKROACH_DSN"])
    if env.get("PF_SQLALCHEMY_URL"):
        from .sqlalchemy_adapter import SQLAlchemyAdapter

        registry["sqlalchemy"] = SQLAlchemyAdapter(env["PF_SQLALCHEMY_URL"])
    supabase_url, supabase_key = env.get("PF_SUPABASE_URL"), env.get("PF_SUPABASE_SERVICE_ROLE_KEY")
    if bool(supabase_url) != bool(supabase_key):
        raise ConfigError(
            "PF_SUPABASE_URL and PF_SUPABASE_SERVICE_ROLE_KEY must be set together"
        )
    if supabase_url:
        from .supabase_adapter import SupabaseAdapter

        registry["supabase"] = SupabaseAdapter(supabase_url, supabase_key or "")
    if env.get("PF_CLICKHOUSE_URL"):
        from .clickhouse_adapter import ClickHouseAdapter

        registry["clickhouse"] = ClickHouseAdapter(
            env["PF_CLICKHOUSE_URL"],
            database=env.get("PF_CLICKHOUSE_DATABASE", "default"),
            username=env.get("PF_CLICKHOUSE_USER", "default"),
            password=env.get("PF_CLICKHOUSE_PASSWORD", ""),
        )
    return registry
