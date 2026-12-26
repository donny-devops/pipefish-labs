import tempfile
import unittest
from pathlib import Path
from security.secret_scanner_manager import SecretScannerManager, shannon_entropy, is_allowlisted

class TestSecretScannerManager(unittest.TestCase):
    def setUp(self):
        self.manager = SecretScannerManager()

    def test_shannon_entropy_calculation(self):
        self.assertEqual(shannon_entropy(""), 0.0)
        # Uniform random distribution has higher entropy than single char repeat
        single_char = "AAAAAAAAAAAAAAAAAAAAAAAA"
        random_hex = "4f3a8b2c1d9e0f7a6b5c4d3e"
        self.assertLess(shannon_entropy(single_char), shannon_entropy(random_hex))

    def test_is_allowlisted(self):
        self.assertTrue(is_allowlisted("mock_api_key_12345"))
        self.assertTrue(is_allowlisted("test_token_secret_value"))
        self.assertTrue(is_allowlisted("placeholder_secret"))
        self.assertFalse(is_allowlisted("unauthorized_production_key_sample"))

    def test_repo_scan_is_clean(self):
        findings = self.manager.scan()
        critical_findings = [f for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(len(critical_findings), 0, f"Found unexpected critical secrets: {critical_findings}")

    def _scan_fixture(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel_path, content in files.items():
                target = root / rel_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            return SecretScannerManager(root_dir=tmp).scan()

    def test_retired_default_webhook_secret_is_detected_in_source_forms(self):
        # The retired default is assembled at runtime so the literal never re-enters the repository.
        retired = "_".join(["whsec", "pipefish", "labs", "default", "edge", "secret"])
        findings = self._scan_fixture({
            "src/index.ts": f'const secret = env.WEBHOOK_SECRET || "{retired}";\n',
            "sdk/index.html": f'<input type="text" id="webhook-secret-input" value="{retired}">\n',
        })
        flagged = {(f.file_path, f.rule_id, f.severity) for f in findings}
        self.assertIn(("src/index.ts", "webhook_signing_secret_literal", "CRITICAL"), flagged)
        self.assertIn(("sdk/index.html", "webhook_signing_secret_literal", "CRITICAL"), flagged)

    def test_allowlisted_value_earlier_on_the_line_does_not_hide_a_secret(self):
        retired = "_".join(["whsec", "pipefish", "labs", "default", "edge", "secret"])
        findings = self._scan_fixture({
            "src/index.ts": f'const secrets = ["whsec_test_secret_9941", "{retired}"];\n',
        })
        snippets = [(f.rule_id, f.snippet) for f in findings]
        self.assertIn(("webhook_signing_secret_literal", retired), snippets)
        self.assertNotIn(("webhook_signing_secret_literal", "whsec_test_secret_9941"), snippets)

    def test_allowlisted_webhook_secret_fixtures_are_not_flagged(self):
        findings = self._scan_fixture({
            "sdk/webhook_example.py": 'SECRET = "whsec_test_secret_9941"\n',
            "docs/sample.md": "Use `whsec_sample_secret_value` in local examples.\n",
        })
        self.assertEqual(findings, [])

    def test_report_generation(self):
        findings = self.manager.scan()
        report = self.manager.generate_report(findings)
        self.assertIn("status", report)
        self.assertIn("findings_by_severity", report)
        self.assertEqual(report["status"], "CLEAN")

if __name__ == "__main__":
    unittest.main()