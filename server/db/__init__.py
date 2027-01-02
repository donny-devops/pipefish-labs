"""Database administration layer: one interface, seven backends.

Backends: SQLite, DuckDB, PostgreSQL, CockroachDB, SQLAlchemy (any URL),
Supabase (PostgREST), ClickHouse (HTTP interface).

Safety contract for every backend:
- parameterized queries only - the API has no string-interpolation path;
- read-only by default - a read-only adapter rejects non-SELECT
  statements at this layer before anything reaches the server;
- per-query row caps and connect/statement timeouts;
- admin operations (migrations) require an explicitly non-read-only
  adapter instance.
"""

from .base import AdapterCapabilities, DatabaseAdapter, QueryResult
from .registry import build_registry

__all__ = ["AdapterCapabilities", "DatabaseAdapter", "QueryResult", "build_registry"]
