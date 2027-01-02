"""DB layer tests against real local SQLite, DuckDB, and SQLAlchemy/SQLite."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from server.db.duckdb_adapter import DuckDBAdapter
from server.db.migrations import MigrationRunner
from server.db.sqlalchemy_adapter import SQLAlchemyAdapter
from server.db.sqlite_adapter import SQLiteAdapter
from server.errors import NotFoundError, QueryRejectedError


class SQLiteLiveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "test.db")
        admin = SQLiteAdapter(self.db_path, read_only=False)
        admin.run_admin("CREATE TABLE widgets (id INTEGER PRIMARY KEY, name TEXT)")
        admin.run_admin("INSERT INTO widgets (name) VALUES (?)", ["alpha"])
        admin.run_admin("INSERT INTO widgets (name) VALUES (?)", ["beta"])
        self.db = SQLiteAdapter(self.db_path)  # read-only default

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_health_and_query_with_params(self) -> None:
        self.assertTrue(self.db.health()["ok"])
        result = self.db.run_query("SELECT name FROM widgets WHERE name = ?", ["alpha"])
        self.assertEqual(result.rows, [{"name": "alpha"}])
        # A parameter is data, never SQL: the injection string matches nothing.
        injected = self.db.run_query(
            "SELECT name FROM widgets WHERE name = ?", ["' OR 1=1 --"]
        )
        self.assertEqual(injected.rows, [])

    def test_list_and_describe(self) -> None:
        self.assertEqual(self.db.list_tables(), ["widgets"])
        info = self.db.describe_table("widgets")
        self.assertEqual([c["name"] for c in info.columns], ["id", "name"])
        with self.assertRaises(NotFoundError):
            self.db.describe_table("nope")

    def test_read_only_rejects_writes(self) -> None:
        for sql in (
            "INSERT INTO widgets (name) VALUES ('x')",
            "DELETE FROM widgets",
            "DROP TABLE widgets",
            "SELECT * FROM widgets; DELETE FROM widgets",
            "WITH t AS (DELETE FROM widgets RETURNING *) SELECT * FROM t",
            "SELECT * INTO backup FROM widgets",
        ):
            with self.assertRaises(QueryRejectedError, msg=sql):
                self.db.run_query(sql)
        self.assertEqual(self.db.run_query("SELECT COUNT(*) AS n FROM widgets").rows,
                         [{"n": 2}])

    def test_row_cap_truncates(self) -> None:
        result = self.db.run_query("SELECT name FROM widgets ORDER BY name", row_cap=1)
        self.assertEqual(result.row_count, 1)
        self.assertTrue(result.truncated)

    def test_admin_requires_writable_adapter(self) -> None:
        with self.assertRaises(QueryRejectedError):
            self.db.run_admin("DELETE FROM widgets")


class MigrationsTest(unittest.TestCase):
    def test_ordered_apply_and_idempotent_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "migrations"
            mig_dir.mkdir()
            (mig_dir / "0001_create.sql").write_text(
                "CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT);"
            )
            (mig_dir / "0002_seed.sql").write_text(
                "INSERT INTO items (label) VALUES ('one');"
            )
            adapter = SQLiteAdapter(str(Path(tmp) / "app.db"), read_only=False)
            runner = MigrationRunner(adapter)
            applied = runner.apply(mig_dir)
            self.assertEqual(applied, ["0001_create.sql", "0002_seed.sql"])
            self.assertEqual(runner.apply(mig_dir), [])  # ledger makes reruns no-ops
            rows = adapter.run_query("SELECT label FROM items").rows
            self.assertEqual(rows, [{"label": "one"}])

    def test_runner_rejects_read_only_adapter(self) -> None:
        with self.assertRaises(Exception):
            MigrationRunner(SQLiteAdapter(":memory:"))


class DuckDBLiveTest(unittest.TestCase):
    def test_round_trip(self) -> None:
        admin = DuckDBAdapter(":memory:", read_only=False)
        admin.run_admin("CREATE TABLE events (id INTEGER, kind VARCHAR)")
        admin.run_admin("INSERT INTO events VALUES (?, ?)", [1, "click"])
        db = DuckDBAdapter(":memory:", read_only=False)
        # In-memory DuckDB instances are per-connection; use the admin one for reads.
        self.assertIn("events", admin.list_tables())
        result = admin.run_query("SELECT kind FROM events WHERE id = ?", [1])
        self.assertEqual(result.rows, [{"kind": "click"}])
        info = admin.describe_table("events")
        self.assertEqual([c["name"] for c in info.columns], ["id", "kind"])
        self.assertTrue(db.health()["ok"])


class SQLAlchemyLiveTest(unittest.TestCase):
    def test_sqlite_engine_round_trip(self) -> None:
        admin = SQLAlchemyAdapter("sqlite:///:memory:", read_only=False)
        admin.run_admin("CREATE TABLE notes (id INTEGER PRIMARY KEY, body VARCHAR)")
        admin.run_admin("INSERT INTO notes (body) VALUES (:body)", {"body": "hello"})
        result = admin.run_query("SELECT body FROM notes WHERE body = :body",
                                  {"body": "hello"})
        self.assertEqual(result.rows, [{"body": "hello"}])
        self.assertEqual(admin.list_tables(), ["notes"])
        info = admin.describe_table("notes")
        self.assertEqual([c["name"] for c in info.columns], ["id", "body"])


if __name__ == "__main__":
    unittest.main()


class MigrationsBackendGuardTest(unittest.TestCase):
    def test_named_placeholder_backend_refused_up_front(self) -> None:
        from server.errors import ConfigError

        with self.assertRaises(ConfigError):
            MigrationRunner(SQLAlchemyAdapter("sqlite:///:memory:", read_only=False))
