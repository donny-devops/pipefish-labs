"""Regression tests for the CodeQL fixes in the DB layer.

Covers:
- identifier validation/quoting (identifiers.py) - malicious table names
  are rejected with QueryRejectedError before any query executes, on the
  live SQLite adapter and (validation-order) on the mocked-transport
  PostgreSQL and SQLAlchemy adapters;
- the read-only classifier in safety.py - the block-comment stripper is
  a hand-rolled linear scanner (the old regex backtracked polynomially);
  these tests pin its verdicts against the pre-fix regex implementation
  on a corpus including adversarial shapes, and bound its runtime on a
  large hostile input;
- the round-2 describe_table provenance breaks - the PostgreSQL query
  binds schema and table name as parameters (asserted against a mocked
  driver), the SQLite PRAGMA is fed only the name the database itself
  returned from a parameterized sqlite_master lookup, and describe
  works end to end on real tables and views.
"""

import importlib.util
import sys
import tempfile
import time
import types
import unittest
import unittest.mock as mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from server.db import safety
from server.db.identifiers import quote_identifier, validate_identifier
from server.db.postgres_adapter import PostgresAdapter
from server.db.sqlalchemy_adapter import SQLAlchemyAdapter
from server.db.sqlite_adapter import SQLiteAdapter
from server.errors import NotFoundError, QueryRejectedError

MALICIOUS_IDENTIFIERS = [
    "users; DROP TABLE users",
    'x" OR "1"="1',
    "widgets--",
    "widgets/*",
    "wid gets",
    "123widgets",
    "public.widgets.extra",
    "public.",
    ".widgets",
    "",
    "widgets\n",
    "wídgets",
    'widgets"; DROP TABLE widgets; --',
]


class IdentifierValidationTest(unittest.TestCase):
    def test_valid_identifiers_pass_unchanged(self) -> None:
        for name in ("widgets", "_private", "A1", "public.widgets", "my_schema.t2"):
            self.assertEqual(validate_identifier(name), name)

    def test_malicious_identifiers_rejected(self) -> None:
        for name in MALICIOUS_IDENTIFIERS:
            with self.assertRaises(QueryRejectedError, msg=name):
                validate_identifier(name)
            with self.assertRaises(QueryRejectedError, msg=name):
                quote_identifier(name)

    def test_quoting_shape(self) -> None:
        self.assertEqual(quote_identifier("widgets"), '"widgets"')
        self.assertEqual(quote_identifier("public.widgets"), '"public"."widgets"')
        self.assertEqual(quote_identifier("widgets", quote="`"), "`widgets`")


class AdapterIdentifierRejectionTest(unittest.TestCase):
    def test_sqlite_rejects_before_query_and_table_survives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "app.db")
            admin = SQLiteAdapter(path, read_only=False)
            admin.run_admin("CREATE TABLE widgets (id INTEGER PRIMARY KEY, name TEXT)")
            admin.run_admin("INSERT INTO widgets (name) VALUES (?)", ["alpha"])
            for bad in MALICIOUS_IDENTIFIERS:
                with self.assertRaises(QueryRejectedError, msg=bad):
                    admin.describe_table(bad)
            # Nothing was executed against the database: the table and
            # its row are intact, and a normal describe still works.
            self.assertEqual(admin.list_tables(), ["widgets"])
            info = admin.describe_table("widgets")
            self.assertEqual([c["name"] for c in info.columns], ["id", "name"])
            self.assertEqual(
                admin.run_query("SELECT name FROM widgets").rows, [{"name": "alpha"}])

    def test_sqlite_wellformed_unknown_table_is_not_found(self) -> None:
        db = SQLiteAdapter(":memory:")
        with self.assertRaises(NotFoundError):
            db.describe_table("nope")

    def test_postgres_validation_precedes_any_driver_use(self) -> None:
        # psycopg is deliberately NOT mocked here: if validation did not
        # run first, describe_table would try to connect (ImportError or
        # a connection error), not raise QueryRejectedError.
        adapter = PostgresAdapter("postgresql://u:p@db.internal:5432/app")
        for bad in MALICIOUS_IDENTIFIERS:
            with self.assertRaises(QueryRejectedError, msg=bad):
                adapter.describe_table(bad)

    def test_sqlalchemy_validation_precedes_engine_creation(self) -> None:
        adapter = SQLAlchemyAdapter("sqlite:///:memory:")
        for bad in MALICIOUS_IDENTIFIERS:
            with self.assertRaises(QueryRejectedError, msg=bad):
                adapter.describe_table(bad)
        with self.assertRaises(NotFoundError):
            adapter.describe_table("nope")


class _RecordingCursor:
    """Minimal psycopg cursor double: records every execute() call and
    answers the two information_schema queries describe_table issues."""

    def __init__(self, conn: "_RecordingConn") -> None:
        self._conn = conn
        self.description = None
        self._rows: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._conn.executions.append((sql, params))
        if "information_schema.tables" in sql:
            self._rows = [{"name": "widgets"}]
        elif "information_schema.columns" in sql:
            self._rows = [
                {"name": "id", "type": "integer", "nullable": "NO",
                 "default": None},
                {"name": "name", "type": "text", "nullable": "YES",
                 "default": None},
            ]
        else:
            self._rows = []
        self.description = [("name",)] if self._rows else None

    def fetchmany(self, n):
        return self._rows[:n]


class _RecordingConn:
    closed = False
    read_only = False

    def __init__(self) -> None:
        self.executions: list = []
        self._cursor = _RecordingCursor(self)

    def cursor(self):
        return self._cursor

    def commit(self):
        pass


def _fake_psycopg_module(conn: _RecordingConn) -> types.ModuleType:
    module = types.ModuleType("psycopg")
    module.connect = lambda *a, **kw: conn  # type: ignore[attr-defined]
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = lambda cursor, row: row  # type: ignore[attr-defined]
    module.rows = rows  # type: ignore[attr-defined]
    return module


class DescribeProvenanceTest(unittest.TestCase):
    """Round 2: describe_table after the provenance breaks."""

    def test_postgres_describe_binds_schema_and_name_as_parameters(self) -> None:
        conn = _RecordingConn()
        fake = _fake_psycopg_module(conn)
        with mock.patch.dict(sys.modules,
                             {"psycopg": fake, "psycopg.rows": fake.rows}):
            adapter = PostgresAdapter("postgresql://u:p@db.internal:5432/app")
            info = adapter.describe_table("widgets")
        self.assertEqual([c["name"] for c in info.columns], ["id", "name"])
        self.assertEqual([c["nullable"] for c in info.columns], [False, True])
        columns_calls = [(sql, params) for sql, params in conn.executions
                         if "information_schema.columns" in sql]
        self.assertEqual(len(columns_calls), 1)
        sql, params = columns_calls[0]
        # Both values travel as bound parameters; neither the schema
        # literal nor the table name appears in the SQL text.
        self.assertIn("table_schema = %s AND table_name = %s", sql)
        self.assertEqual(params, ("public", "widgets"))
        self.assertNotIn("widgets", sql)
        self.assertNotIn("'public'", sql)

    def test_sqlite_describe_end_to_end_table_and_view(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "app.db")
            admin = SQLiteAdapter(path, read_only=False)
            admin.run_admin(
                "CREATE TABLE widgets (id INTEGER PRIMARY KEY, "
                "name TEXT NOT NULL DEFAULT 'anon', score REAL)")
            admin.run_admin("INSERT INTO widgets (name, score) VALUES (?, ?)",
                            ["alpha", 1.5])
            admin.run_admin(
                "CREATE VIEW widget_names AS SELECT name FROM widgets")
            db = SQLiteAdapter(path)  # read-only adapter for the describes
            info = db.describe_table("widgets")
            self.assertEqual([c["name"] for c in info.columns],
                             ["id", "name", "score"])
            by_name = {c["name"]: c for c in info.columns}
            self.assertTrue(by_name["id"]["primary_key"])
            self.assertFalse(by_name["name"]["nullable"])
            self.assertEqual(by_name["name"]["default"], "'anon'")
            # The parameterized sqlite_master lookup covers views too.
            view = db.describe_table("widget_names")
            self.assertEqual([c["name"] for c in view.columns], ["name"])
            with self.assertRaises(NotFoundError):
                db.describe_table("missing_table")

    def test_sqlite_describe_rejects_existing_but_malformed_name(self) -> None:
        # A table can exist under a name the identifier grammar rejects
        # (created here through quoted DDL). describe_table must refuse
        # it at the validation gate, before any query runs.
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "app.db")
            admin = SQLiteAdapter(path, read_only=False)
            admin.run_admin('CREATE TABLE "odd name" (id INTEGER)')
            with self.assertRaises(QueryRejectedError):
                admin.describe_table("odd name")

    def test_sqlalchemy_describe_end_to_end(self) -> None:
        adapter = SQLAlchemyAdapter("sqlite:///:memory:", read_only=False)
        adapter.run_admin(
            "CREATE TABLE notes (id INTEGER PRIMARY KEY, body VARCHAR)")
        info = adapter.describe_table("notes")
        self.assertEqual([c["name"] for c in info.columns], ["id", "body"])
        self.assertTrue(info.columns[0]["primary_key"])
        self.assertFalse(info.columns[1]["primary_key"])


def _load_prefix_safety():
    """Load the pre-fix safety.py (regex stripper) for verdict comparison.

    The pristine file is staged next to the server/ tree for this
    verification only; it is not part of the shipped package. Its
    relative import is stripped and the same QueryRejectedError class is
    injected, so verdicts compare exception-for-exception.
    """
    pristine = (Path(__file__).resolve().parents[2]
                / "pristine_safety_prefix.py")
    if not pristine.exists():
        return None
    source = pristine.read_text()
    source = source.replace("from ..errors import QueryRejectedError", "")
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("safety_prefix", loader=None))
    module.__dict__["QueryRejectedError"] = QueryRejectedError
    exec(compile(source, str(pristine), "exec"), module.__dict__)  # noqa: S102 - loads the staged pre-fix source for verdict comparison
    return module


VERDICT_CORPUS = [
    "SELECT 1",
    "SELECT name FROM widgets WHERE name = 'alpha'",
    "select * from t where x = '/* not a comment */'",
    'SELECT "/* also not a comment */" FROM t',
    "SELECT /* comment */ 1",
    "SELECT /* multi\nline\ncomment */ 1",
    "SELECT 1 /* trailing",
    "SELECT /* unterminated",
    "SELECT 'it''s' /* c */ FROM t",
    'SELECT "say ""hi""" FROM t',
    "SELECT -- line comment\n1",
    "SELECT 1; SELECT 2",
    "INSERT INTO widgets (name) VALUES ('x')",
    "DELETE FROM widgets",
    "DROP TABLE widgets",
    "SELECT * FROM widgets; DELETE FROM widgets",
    "WITH t AS (DELETE FROM widgets RETURNING *) SELECT * FROM t",
    "WITH t AS (SELECT 1) SELECT * FROM t",
    "SELECT * INTO backup FROM widgets",
    "PRAGMA table_info(widgets)",
    "PRAGMA journal_mode = WAL",
    "EXPLAIN SELECT 1",
    "/* lead */ SELECT 1",
    "SELECT -- note\n/* never closed",
    "SELECT 'a--b' FROM t",
    "SELECT '/*' FROM t",
    "/* a /* b */ SELECT 1",
    "SELECT */ 1",
    "",
    "   ",
]


class SafetyScannerTest(unittest.TestCase):
    def test_verdicts_match_prefix_implementation(self) -> None:
        prefix = _load_prefix_safety()
        if prefix is None:
            self.skipTest("pristine pre-fix safety.py not staged for comparison")
        for sql in VERDICT_CORPUS:
            with self.subTest(sql=sql):
                try:
                    prefix.assert_read_only(sql)
                    expected = "ok"
                except QueryRejectedError:
                    expected = "rejected"
                try:
                    safety.assert_read_only(sql)
                    actual = "ok"
                except QueryRejectedError:
                    actual = "rejected"
                self.assertEqual(actual, expected)

    def test_known_verdicts(self) -> None:
        for sql in ("SELECT 1", "SELECT /* c */ 1", "PRAGMA table_info(widgets)",
                    "SELECT '/* not a comment */' FROM t"):
            safety.assert_read_only(sql)  # must not raise
        for sql in ("INSERT INTO t VALUES (1)", "SELECT 1; DROP TABLE t",
                    "DELETE /* comment */ FROM t"):
            with self.assertRaises(QueryRejectedError, msg=sql):
                safety.assert_read_only(sql)

    def test_adversarial_inputs_stay_linear(self) -> None:
        # Shapes that made the old regex backtrack: long runs of block
        # comment openers with no closer, and near-miss closers.
        hostile = [
            "a" + "/*" * 20000,
            "/*" + "a/*" * 20000,
            "SELECT " + "/*" * 20000,
            "/*" + "*" * 100000,
            "SELECT '" + "/*" * 20000 + "' FROM t",
        ]
        started = time.monotonic()
        outcomes: list[str] = []
        for sql in hostile:
            try:
                safety.assert_read_only(sql)
            except QueryRejectedError as exc:
                # Rejection is an acceptable verdict for hostile input;
                # record it so the assertions below can prove every
                # input produced exactly one verdict and that no other
                # exception type escaped the classifier.
                outcomes.append(type(exc).__name__)
            else:
                outcomes.append("allowed")
        elapsed = time.monotonic() - started
        self.assertEqual(len(outcomes), len(hostile))
        self.assertLessEqual(set(outcomes), {"allowed", "QueryRejectedError"})
        self.assertLess(elapsed, 5.0,
                        f"classifier took {elapsed:.2f}s on hostile input")


if __name__ == "__main__":
    unittest.main()
