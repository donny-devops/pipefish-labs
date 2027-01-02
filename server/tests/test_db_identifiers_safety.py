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
  large hostile input.
"""

import importlib.util
import sys
import tempfile
import time
import unittest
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
        for sql in hostile:
            try:
                safety.assert_read_only(sql)
            except QueryRejectedError:
                pass
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5.0,
                        f"classifier took {elapsed:.2f}s on hostile input")


if __name__ == "__main__":
    unittest.main()
