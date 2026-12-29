"""
D1 lead store schema (db/d1/migrations), applied to an in-memory SQLite
database, the engine Cloudflare D1 runs. Also cross-checks the schema against
the Worker (src/leads.ts) and wrangler.jsonc so the three cannot drift apart:
a plan the Worker accepts but the schema rejects would turn every such lead
into a 503.
"""

import json
import re
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = ROOT / "db" / "d1" / "migrations"
WORKER_LEADS = ROOT / "src" / "leads.ts"
WRANGLER_CONFIG = ROOT / "wrangler.jsonc"

VALID_ROW = {
    "id": "pfl_lead_0123456789abcdef0123",
    "created_at": "2026-12-26T12:00:00.000Z",
    "plan": "capture",
    "name": "Jane Doe",
    "email": "jane@example.com",
    "company": "Acme Home Services",
    "phone": None,
    "usecase": None,
    "source": "/services-solutions/",
}


def worker_plan_keys():
    source = WORKER_LEADS.read_text(encoding="utf-8")
    block = re.search(r"export const LEAD_PLANS = Object\.freeze\(\{(.*?)\}", source, re.DOTALL)
    if block is None:
        raise AssertionError("LEAD_PLANS not found in src/leads.ts")
    return set(re.findall(r'^\s*"?([a-z-]+)"?\s*:', block.group(1), re.MULTILINE))


def load_wrangler_config():
    lines = WRANGLER_CONFIG.read_text(encoding="utf-8").splitlines()
    return json.loads("\n".join(line for line in lines if not line.lstrip().startswith("//")))


class TestLeadsD1Migration(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        for migration in sorted(MIGRATIONS_DIR.glob("*.sql")):
            self.db.executescript(migration.read_text(encoding="utf-8"))

    def tearDown(self):
        self.db.close()

    def insert(self, **overrides):
        row = {**VALID_ROW, **overrides}
        columns = ", ".join(row)
        placeholders = ", ".join(f":{name}" for name in row)
        self.db.execute(f"INSERT INTO leads ({columns}) VALUES ({placeholders})", row)

    def assertRejected(self, **overrides):
        with self.assertRaises(sqlite3.IntegrityError, msg=f"schema accepted {overrides}"):
            self.insert(**overrides)

    def test_migrations_are_numbered_in_order(self):
        names = sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql"))
        self.assertTrue(names, "no D1 migrations found")
        self.assertEqual(names[0], "0001_create_leads.sql")
        for name in names:
            self.assertRegex(name, r"^\d{4}_[a-z0-9_]+\.sql$")

    def test_valid_lead_is_stored_with_status_new(self):
        self.insert()
        status = self.db.execute("SELECT status FROM leads WHERE id = ?", (VALID_ROW["id"],)).fetchone()[0]
        self.assertEqual(status, "new")

    def test_table_is_strict(self):
        strict = self.db.execute("SELECT strict FROM pragma_table_list WHERE name = 'leads'").fetchone()[0]
        self.assertEqual(strict, 1)

    def test_plan_check_rejects_values_outside_the_allowlist(self):
        for plan in ("growth", "starter", "enterprise", "Capture", ""):
            self.assertRejected(plan=plan)
        for plan in ("capture", "capture-recover", "operations", "custom"):
            self.insert(id=f"pfl_lead_{plan}", plan=plan)

    def test_plan_allowlist_matches_the_worker(self):
        sql = (MIGRATIONS_DIR / "0001_create_leads.sql").read_text(encoding="utf-8")
        check = re.search(r"CHECK \(plan IN \(([^)]*)\)\)", sql)
        self.assertIsNotNone(check, "plan CHECK constraint not found")
        schema_plans = set(re.findall(r"'([^']+)'", check.group(1)))
        self.assertEqual(schema_plans, worker_plan_keys())
        self.assertEqual(schema_plans, {"capture", "capture-recover", "operations", "custom"})

    def test_worker_insert_statement_matches_the_schema(self):
        source = WORKER_LEADS.read_text(encoding="utf-8")
        columns = re.search(r"INSERT INTO leads \(([^)]+)\)", source)
        self.assertIsNotNone(columns, "INSERT_LEAD_SQL not found in src/leads.ts")
        names = [name.strip() for name in columns.group(1).split(",")]
        self.assertEqual(names, list(VALID_ROW))
        placeholders = ", ".join(f"?{index}" for index in range(1, len(names) + 1))
        self.db.execute(f"INSERT INTO leads ({', '.join(names)}) VALUES ({placeholders})", tuple(VALID_ROW.values()))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 1)

    def test_email_must_be_stored_lower_case(self):
        self.assertRejected(email="Jane@Example.com")

    def test_length_caps(self):
        self.insert(name="n" * 120, company="c" * 160, usecase="u" * 2000, phone="1" * 40, source="/" + "s" * 199)
        self.assertRejected(id="pfl_lead_2", name="n" * 121)
        self.assertRejected(id="pfl_lead_3", company="c" * 161)
        self.assertRejected(id="pfl_lead_4", usecase="u" * 2001)
        self.assertRejected(id="pfl_lead_5", phone="1" * 41)
        self.assertRejected(id="pfl_lead_6", source="/" + "s" * 200)
        self.assertRejected(id="pfl_lead_7", name="")

    def test_required_columns_are_not_null(self):
        for column in ("created_at", "plan", "name", "email", "company"):
            self.assertRejected(**{column: None})

    def test_id_is_a_prefixed_primary_key(self):
        self.insert()
        self.assertRejected(email="second@example.com")
        self.assertRejected(id="lead_123")

    def test_status_is_constrained(self):
        self.insert()
        self.db.execute("UPDATE leads SET status = 'qualified' WHERE id = ?", (VALID_ROW["id"],))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE leads SET status = 'archived' WHERE id = ?", (VALID_ROW["id"],))

    def test_hot_path_queries_use_indexes(self):
        triage = self.db.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM leads WHERE status = 'new' ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
        self.assertIn("idx_leads_status_created_at", " ".join(row[-1] for row in triage))
        by_email = self.db.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM leads WHERE email = ? ORDER BY created_at DESC", ("jane@example.com",)
        ).fetchall()
        self.assertIn("idx_leads_email_created_at", " ".join(row[-1] for row in by_email))


    def test_retention_purge_uses_the_created_at_index(self):
        plan = self.db.execute(
            "EXPLAIN QUERY PLAN DELETE FROM leads WHERE created_at < ?1", ("2026-09-27T12:00:00.000Z",)
        ).fetchall()
        self.assertIn("idx_leads_created_at", " ".join(row[-1] for row in plan))


class TestLeadRetentionDisclosure(unittest.TestCase):
    """Every form that posts to /api/v1/leads must disclose the retention period."""

    NOTICE = "They are stored for up to 90 days, then deleted."
    FORM_PAGES = {
        "index.html": 1,
        "demo/index.html": 1,
        "services-solutions/index.html": 1,
        "trust/index.html": 2,  # CISO audit package and mutual NDA forms
    }

    def test_each_lead_form_shows_the_retention_notice(self):
        for page, forms in self.FORM_PAGES.items():
            html = (ROOT / page).read_text(encoding="utf-8")
            self.assertEqual(html.count(self.NOTICE), forms, page)

    def test_notice_matches_the_configured_retention(self):
        config = load_wrangler_config()
        self.assertEqual(config["vars"]["LEADS_RETENTION_DAYS"], "90")

    def test_scheduled_trigger_exists_for_the_purge(self):
        config = load_wrangler_config()
        self.assertTrue(config["triggers"]["crons"], "purgeExpiredLeads runs from the scheduled handler")

    def test_zdr_exception_is_documented(self):
        policy = (ROOT / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        self.assertIn("Documented exception: website lead intake", policy)
        self.assertIn("LEADS_RETENTION_DAYS", policy)


class TestLeadsWranglerBindings(unittest.TestCase):
    def setUp(self):
        self.config = load_wrangler_config()

    def test_d1_binding_points_at_the_migrations(self):
        databases = {db["binding"]: db for db in self.config.get("d1_databases", [])}
        self.assertIn("LEADS_DB", databases)
        self.assertEqual(databases["LEADS_DB"]["database_name"], "pipefish-leads")
        self.assertEqual(databases["LEADS_DB"]["migrations_dir"], "db/d1/migrations")
        self.assertTrue((ROOT / databases["LEADS_DB"]["migrations_dir"]).is_dir())

    def test_rate_limit_bindings_exist(self):
        limiters = {rl["name"]: rl for rl in self.config.get("ratelimits", [])}
        for name in ("LEADS_IP_RATE_LIMITER", "LEADS_EMAIL_RATE_LIMITER"):
            self.assertIn(name, limiters)
            self.assertIn(limiters[name]["simple"]["period"], (10, 60))
            self.assertGreater(limiters[name]["simple"]["limit"], 0)
        namespace_ids = [rl["namespace_id"] for rl in limiters.values()]
        self.assertEqual(len(namespace_ids), len(set(namespace_ids)))

    def test_no_secrets_in_config(self):
        variables = self.config.get("vars", {})
        self.assertNotIn("RESEND_API_KEY", variables)
        for value in variables.values():
            self.assertNotRegex(str(value), r"^re_[A-Za-z0-9]{8,}")


if __name__ == "__main__":
    unittest.main()
