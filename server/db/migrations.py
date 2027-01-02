"""Ordered .sql migrations with a bookkeeping table.

Mirrors the repo's D1 convention (``db/d1/migrations/0001_*.sql`` +
a ``d1_migrations``-style ledger): files are applied in filename order,
each exactly once, and the ledger records name + applied timestamp.
Migrations run through ``run_admin``, so the adapter must be created
with ``read_only=False`` - a deliberate, visible act.
"""

from __future__ import annotations

from pathlib import Path

from ..errors import ConfigError
from .base import DatabaseAdapter

LEDGER_TABLE = "pf_migrations"
_CREATE_LEDGER = (
    f"CREATE TABLE IF NOT EXISTS {LEDGER_TABLE} ("
    "name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
)


def _split_statements(sql: str) -> list[str]:
    return [stmt.strip() for stmt in sql.split(";") if stmt.strip()]


class MigrationRunner:
    def __init__(self, adapter: DatabaseAdapter) -> None:
        if adapter.read_only:
            raise ConfigError("migrations require a non-read-only (admin) adapter")
        if not adapter.capabilities.admin_sql:
            raise ConfigError(
                f"{adapter.capabilities.backend} does not support admin SQL migrations"
            )
        if adapter.capabilities.parameterized not in ("qmark", "format"):
            raise ConfigError(
                "migrations support qmark/format placeholder backends in Phase 1; "
                f"{adapter.capabilities.backend} uses "
                f"{adapter.capabilities.parameterized!r} placeholders"
            )
        self.adapter = adapter

    def _applied(self) -> set[str]:
        self.adapter.run_admin(_CREATE_LEDGER)
        result = self.adapter.run_admin(f"SELECT name FROM {LEDGER_TABLE}")
        return {row["name"] for row in result.rows}

    def pending(self, directory: str | Path) -> list[Path]:
        files = sorted(Path(directory).glob("*.sql"))
        applied = self._applied()
        return [path for path in files if path.name not in applied]

    def apply(self, directory: str | Path) -> list[str]:
        """Apply every pending migration in order. Returns applied names."""
        applied_now: list[str] = []
        for path in self.pending(directory):
            for statement in _split_statements(path.read_text(encoding="utf-8")):
                self.adapter.run_admin(statement)
            self.adapter.run_admin(
                f"INSERT INTO {LEDGER_TABLE} (name) VALUES (?)"
                if self.adapter.capabilities.parameterized == "qmark"
                else f"INSERT INTO {LEDGER_TABLE} (name) VALUES (%s)",
                [path.name],
            )
            applied_now.append(path.name)
        return applied_now
