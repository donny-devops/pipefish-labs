"""Adapter contract tests with mocked transports (no live servers).

These prove the request/response mapping for PostgreSQL, CockroachDB,
Supabase, and ClickHouse. They do NOT prove live-server behavior - see
REPORT.md.
"""

import sys
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx

from server.db.clickhouse_adapter import ClickHouseAdapter
from server.db.postgres_adapter import CockroachDBAdapter, PostgresAdapter
from server.db.supabase_adapter import SupabaseAdapter
from server.errors import CapabilityError, ConfigError


class FakeCursor:
    def __init__(self, rows):
        self._rows = rows
        self.description = [("name",)] if rows else None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.executed = (sql, params)

    def fetchmany(self, n):
        return self._rows[:n]


class FakeConn:
    closed = False
    read_only = False

    def __init__(self):
        self.cursor_instance = FakeCursor([{"name": "widgets"}])

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        pass


def fake_psycopg(conn: FakeConn) -> types.ModuleType:
    module = types.ModuleType("psycopg")
    module.connect = lambda *a, **kw: conn  # type: ignore[attr-defined]
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = lambda cursor, row: row  # type: ignore[attr-defined]
    module.rows = rows  # type: ignore[attr-defined]
    return module


class PostgresMockedTest(unittest.TestCase):
    def test_query_and_tables_via_mocked_driver(self) -> None:
        conn = FakeConn()
        fake = fake_psycopg(conn)
        with unittest.mock.patch.dict(sys.modules, {"psycopg": fake, "psycopg.rows": fake.rows}):
            adapter = PostgresAdapter("postgresql://u:p@db.internal:5432/app")
            self.assertTrue(adapter.health()["ok"])
            self.assertEqual(adapter.list_tables(), ["widgets"])
            sql, params = conn.cursor_instance.executed
            # The last statement the driver saw is list_tables' constant
            # query text; the table name filter is a bound parameter,
            # never interpolated SQL.
            self.assertIn("information_schema.tables", sql)
            self.assertIsNone(params)
            result = adapter.run_query("SELECT name FROM widgets")
            self.assertEqual(result.rows, [{"name": "widgets"}])

    def test_missing_dsn_fails_closed(self) -> None:
        with self.assertRaises(ConfigError):
            PostgresAdapter("")


class CockroachMockedTest(unittest.TestCase):
    def test_dsn_validation(self) -> None:
        for bad in ("", "mysql://u@h/db", "postgresql://h/db",
                    "postgresql://u@h/", "postgresql://u@h"):
            with self.assertRaises(ConfigError, msg=bad):
                CockroachDBAdapter(bad)
        adapter = CockroachDBAdapter("postgresql://u:p@crdb.internal:26257/app")
        self.assertEqual(adapter.capabilities.backend, "cockroachdb")

    def test_connect_sets_statement_timeout_via_set(self) -> None:
        conn = FakeConn()
        fake = fake_psycopg(conn)
        with unittest.mock.patch.dict(sys.modules, {"psycopg": fake, "psycopg.rows": fake.rows}):
            adapter = CockroachDBAdapter("postgresql://u:p@crdb.internal:26257/app")
            adapter.connect()
            sql, params = conn.cursor_instance.executed
            self.assertTrue(sql.startswith("SET statement_timeout"))
            self.assertEqual(params, ("30000ms",))


SUPABASE_SPEC = {
    "paths": {"/widgets": {}, "/gadgets": {}},
    "definitions": {
        "widgets": {
            "properties": {
                "id": {"type": "integer", "format": "bigint"},
                "name": {"type": "string"},
            },
            "required": ["id"],
        }
    },
}


def supabase_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rest/v1/") or request.url.path == "/rest/v1":
            accept = request.headers.get("accept", "")
            if "openapi" in accept:
                return httpx.Response(200, json=SUPABASE_SPEC)
            return httpx.Response(200, json={})
        if request.url.path.endswith("/widgets"):
            return httpx.Response(200, json=[{"id": 1, "name": "alpha"}])
        return httpx.Response(404, json={"message": "not found"})

    return httpx.Client(base_url="https://proj.example/rest/v1/",
                        transport=httpx.MockTransport(handler))


class SupabaseMockedTest(unittest.TestCase):
    def test_tables_describe_and_select(self) -> None:
        adapter = SupabaseAdapter("https://proj.example", "service-key",
                                  client=supabase_client())
        self.assertEqual(adapter.list_tables(), ["gadgets", "widgets"])
        info = adapter.describe_table("widgets")
        self.assertEqual([c["name"] for c in info.columns], ["id", "name"])
        self.assertFalse(info.columns[0]["nullable"])
        result = adapter.select_table("widgets")
        self.assertEqual(result.rows, [{"id": 1, "name": "alpha"}])
        self.assertTrue(adapter.health()["ok"])

    def test_raw_sql_is_an_honest_capability_error(self) -> None:
        adapter = SupabaseAdapter("https://proj.example", "service-key",
                                  client=supabase_client())
        with self.assertRaises(CapabilityError):
            adapter.run_query("SELECT 1")

    def test_missing_key_fails_closed(self) -> None:
        with self.assertRaises(ConfigError):
            SupabaseAdapter("https://proj.example", "")


def clickhouse_client(captured: dict) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        captured["params"] = dict(request.url.params)
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={
            "meta": [{"name": "name", "type": "String"}],
            "data": [{"name": "widgets"}],
        })

    return httpx.Client(base_url="https://ch.example:8443",
                        transport=httpx.MockTransport(handler))


class ClickHouseMockedTest(unittest.TestCase):
    def test_query_binds_params_out_of_band(self) -> None:
        captured: dict = {}
        adapter = ClickHouseAdapter("https://ch.example:8443",
                                    client=clickhouse_client(captured))
        tables = adapter.list_tables()
        self.assertEqual(tables, ["widgets"])
        # The database value travels as a param_<name> parameter, never in SQL text.
        self.assertEqual(captured["params"].get("param_db"), "default")
        self.assertNotIn("default", captured["body"].split("WHERE")[1])
        self.assertIn("{db:String}", captured["body"])


if __name__ == "__main__":
    unittest.main()
