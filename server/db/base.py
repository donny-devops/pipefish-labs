"""The uniform adapter interface and result types."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..errors import CapabilityError, QueryRejectedError
from .safety import assert_read_only

DEFAULT_ROW_CAP = 1000
DEFAULT_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class AdapterCapabilities:
    backend: str
    raw_sql: bool = True
    admin_sql: bool = True
    transactions: bool = True
    parameterized: str = "qmark"  # qmark | format | pyformat | named | http
    notes: str = ""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool = False
    duration_ms: float = 0.0


@dataclass
class TableInfo:
    name: str
    columns: list[dict[str, Any]] = field(default_factory=list)
    kind: str = "table"


class DatabaseAdapter(ABC):
    """One backend behind the uniform contract.

    ``params`` are always bound by the driver - adapters never format
    values into SQL text. ``run_query`` enforces the read-only classifier
    when the adapter is read-only (the default); ``run_admin`` refuses to
    run at all on a read-only adapter.
    """

    capabilities: AdapterCapabilities

    def __init__(self, *, read_only: bool = True, row_cap: int = DEFAULT_ROW_CAP,
                 timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.read_only = read_only
        self.row_cap = row_cap
        self.timeout_seconds = timeout_seconds

    # -- contract -----------------------------------------------------------
    @abstractmethod
    def connect(self) -> Any:
        """Return a live connection/client (implementation-specific)."""

    @abstractmethod
    def _execute(self, sql: str, params: Sequence[Any] | Mapping[str, Any] | None,
                 *, admin: bool) -> QueryResult:
        """Backend execution. ``admin=True`` skips the read-only gate."""

    @abstractmethod
    def list_tables(self) -> list[str]:
        """Return user table names."""

    @abstractmethod
    def describe_table(self, table: str) -> TableInfo:
        """Return column metadata for one table."""

    # -- shared behavior ----------------------------------------------------
    def health(self) -> dict[str, Any]:
        started = time.monotonic()
        try:
            result = self._execute("SELECT 1", None, admin=False)
            ok = result.row_count >= 0
            error = None
        except Exception as exc:  # health must never raise
            ok, error = False, str(exc)
        return {
            "backend": self.capabilities.backend,
            "ok": ok,
            "read_only": self.read_only,
            "duration_ms": round((time.monotonic() - started) * 1000, 3),
            "error": error,
        }

    def run_query(self, sql: str, params: Sequence[Any] | Mapping[str, Any] | None = None,
                  *, row_cap: int | None = None) -> QueryResult:
        if self.read_only:
            assert_read_only(sql)
        started = time.monotonic()
        result = self._execute(sql, params, admin=False)
        cap = self.row_cap if row_cap is None else row_cap
        if len(result.rows) > cap:
            result.rows = result.rows[:cap]
            result.truncated = True
        result.row_count = len(result.rows)
        result.duration_ms = round((time.monotonic() - started) * 1000, 3)
        return result

    def run_admin(self, sql: str, params: Sequence[Any] | Mapping[str, Any] | None = None,
                  ) -> QueryResult:
        if self.read_only:
            raise QueryRejectedError(
                "admin statements require an adapter created with read_only=False"
            )
        return self._execute(sql, params, admin=True)

    def require_raw_sql(self) -> None:
        if not self.capabilities.raw_sql:
            raise CapabilityError(
                f"{self.capabilities.backend} does not expose raw SQL on this interface"
            )


def rows_from_cursor(cursor: Any, cap: int) -> QueryResult:
    columns = [d[0] for d in (cursor.description or [])]
    fetched = cursor.fetchmany(cap + 1)
    truncated = len(fetched) > cap
    rows = [dict(zip(columns, row)) for row in fetched[:cap]]
    return QueryResult(columns=columns, rows=rows, row_count=len(rows), truncated=truncated)
