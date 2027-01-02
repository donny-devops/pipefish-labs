import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from security.secret_scanner_manager import (
    SecretScanFinding, SecretScannerManager, fixture_after_prefix, is_aws_documentation_key, is_fixture_value,
    shannon_entropy,
)

class TestSecretScannerManager(unittest.TestCase):
    def setUp(self):
        self.manager = SecretScannerManager()

    def test_shannon_entropy_calculation(self):
        self.assertEqual(shannon_entropy(""), 0.0)
        # Uniform random distribution has higher entropy than single char repeat
        single_char = "AAAAAAAAAAAAAAAAAAAAAAAA"
        random_hex = "4f3a8b2c1d9e0f7a6b5c4d3e"
        self.assertLess(shannon_entropy(single_char), shannon_entropy(random_hex))

    def test_fixture_checks_only_accept_a_leading_marker(self):
        self.assertTrue(is_fixture_value("mock_api_key_12345"))
        self.assertTrue(is_fixture_value("test_token_secret_value"))
        self.assertTrue(is_fixture_value("placeholder_secret"))
        self.assertTrue(is_fixture_value("whsec_sample_secret_value"))
        self.assertFalse(is_fixture_value("unauthorized_production_key_sample"))
        self.assertFalse(is_fixture_value("prod_test_token_secret_value"))
        self.assertFalse(is_fixture_value("acmeexampletokenvalue"))
        github = fixture_after_prefix(r"gh[pousr]_|github_pat_")
        self.assertTrue(github("ghp_test_" + "a" * 32))
        self.assertFalse(github("ghp_" + "a" * 8 + "test_" + "a" * 24))
        self.assertFalse(github("test_" + "a" * 32))
        self.assertTrue(is_aws_documentation_key("AK" + "IAIOSFODNN7EXAMPLE"))
        self.assertFalse(is_aws_documentation_key("AK" + "IAEXAMPLEQ7W2R9T4Z"))

    def test_placeholder_word_inside_a_value_does_not_exempt_it(self):
        # Copilot review on PR #44: the placeholder alternatives were unanchored, so a literal
        # containing "placeholder" anywhere was exempted. Values are built at runtime so no
        # secret-shaped literal is committed.
        embedded = "prod_" + "placeholder_" + "Q7w2R9t4Z1x8K3m6"
        findings = self._scan_fixture({
            "src/index.ts": f'const s = env.WEBHOOK_SECRET || "{embedded}";\n',
        })
        flagged = {(f.file_path, f.rule_id) for f in findings}
        self.assertIn(("src/index.ts", "worker_secret_literal"), flagged)

    def test_env_var_name_shaped_fallback_literal_is_detected(self):
        # Copilot review on PR #44: a quoted fallback that merely looks like an uppercase
        # environment-variable name was discarded; the Worker accepts it as the literal secret.
        key = "R7QW2_" + "TY9K4_" + "MN8X3_" + "ZP6A1_" + "BC5D0"
        findings = self._scan_fixture({
            "src/voice.ts": f'const v = env.VAPI_WEBHOOK_SECRET || "{key}";\n',
        })
        flagged = {(f.file_path, f.rule_id) for f in findings}
        self.assertIn(("src/voice.ts", "worker_secret_literal"), flagged)

    def test_repo_scan_is_clean(self):
        findings = self.manager.scan()
        blocking = [f.to_dict() for f in findings if f.severity in ("CRITICAL", "HIGH")]
        self.assertEqual(blocking, [], f"Found unexpected CRITICAL or HIGH secrets: {blocking}")

    def test_scan_strict_exits_non_zero_on_critical_or_high_findings(self):
        # Runs the CLI as the pre-commit hook does. Values built at runtime so no token-shaped literal is
        # committed: slack_token is HIGH, aws_access_key is CRITICAL.
        script = Path(__file__).resolve().parent.parent / "security" / "secret_scanner_manager.py"
        cases = {
            "high_only": ({"src/a.ts": f'const t = "{"xo" + "xb-" + "1234567890" + "Q7w2R9t4Z1x8K3m6"}";\n'}, 1),
            "critical": ({"src/a.ts": f'const k = "{"AK" + "IA" + "Q7W2R9T4Z1X8K3M6"}";\n'}, 1),
            "clean": ({"src/a.ts": "const ok = 1;\n"}, 0),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                for rel_path, content in files.items():
                    target = Path(tmp) / rel_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, str(script), "--scan-strict", "--root-dir", tmp],
                    capture_output=True, text=True, timeout=60,
                )
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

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

    def test_allowlisted_value_does_not_excuse_a_secret_in_a_test_like_path(self):
        # "attestation" contains "test"; the old line-wide allowlist applied to such paths.
        retired = "_".join(["whsec", "pipefish", "labs", "default", "edge", "secret"])
        findings = self._scan_fixture({
            "src/attestation.ts": f'const pair = ["whsec_test_secret_9941", "{retired}"];\n',
        })
        snippets = [(f.file_path, f.snippet) for f in findings]
        self.assertIn(("src/attestation.ts", retired), snippets)

    def test_worker_secret_literal_fallbacks_are_detected(self):
        # Built at runtime so no secret-shaped literal is committed. README recommends 64 hex.
        hex64 = "0123456789abcdef" * 4
        hex32 = "fedcba9876543210" * 2
        findings = self._scan_fixture({
            "src/index.ts": f'const secret = env.WEBHOOK_SECRET || "{hex64}";\n',
            "src/voice.ts": f"const vapi = env.VAPI_WEBHOOK_SECRET ?? '{hex32}';\n",
            "sdk/worker_client.py": f'TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "{hex32}")\n',
        })
        flagged = {(f.file_path, f.rule_id, f.severity) for f in findings}
        for path in ("src/index.ts", "src/voice.ts", "sdk/worker_client.py"):
            self.assertIn((path, "worker_secret_literal", "CRITICAL"), flagged)

    def test_resend_inbound_webhook_secret_literals_are_detected(self):
        # Built at runtime so no secret-shaped literal is committed. Svix secrets are 24 bytes of base64.
        b64 = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3"
        findings = self._scan_fixture({
            "src/mail.ts": f'const s = env.RESEND_INBOUND_WEBHOOK_SECRET ?? "{b64}";\n',
            "scripts/env.sh": f"export RESEND_INBOUND_WEBHOOK_SECRET={b64}\n",
        })
        flagged = {(f.file_path, f.rule_id, f.severity) for f in findings}
        for path in ("src/mail.ts", "scripts/env.sh"):
            self.assertIn((path, "worker_secret_literal", "CRITICAL"), flagged)

    def test_worker_secret_rotation_lists_and_assignment_variants_are_detected(self):
        # Values built at runtime so no secret-shaped literal is committed.
        hex64_a, hex64_b = "0123456789abcdef" * 4, "fedcba9876543210" * 4
        hex32 = hex64_a[:32]
        digit_free = "QwErTyUiOpAsDfGhJkLzXcVbNmQwErTy"
        punctuated = "s3cr3t!@#%^&*-+" + "longer=value~x"
        fixture = "whsec_test_secret_9941"
        findings = self._scan_fixture({
            "src/rotation.ts": f'const s = env.WEBHOOK_SECRET || "{hex64_a},{hex64_b}";\n',
            "src/rotation_fixture_first.ts": f'const s = env.WEBHOOK_SECRET ?? "{fixture}, {hex64_b}";\n',
            "src/digit_free.ts": f'const s = env.VAPI_WEBHOOK_SECRET ?? "{digit_free}";\n',
            "src/punctuated.ts": f"const s = env.WEBHOOK_SECRET || '{punctuated}';\n",
            "src/bracketed.ts": f"const t = process.env['TWILIO_AUTH_TOKEN'] || '{hex32}';\n",
            "sdk/bracketed.py": f'os.environ["TWILIO_AUTH_TOKEN"] = "{hex32}"\n',
            "config/.dev.vars": f"TWILIO_AUTH_TOKEN={hex32}\n",
            "scripts/env.sh": f"export VAPI_WEBHOOK_SECRET={hex64_a}\n",
            "deploy/workflow.yml": f"env:\n  TWILIO_AUTH_TOKEN: {hex32}\n",
        })
        flagged = {(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"}
        expected = {
            ("src/rotation.ts", hex64_a),
            ("src/rotation.ts", hex64_b),
            ("src/rotation_fixture_first.ts", hex64_b),
            ("src/digit_free.ts", digit_free),
            ("src/punctuated.ts", punctuated),
            ("src/bracketed.ts", hex32),
            ("sdk/bracketed.py", hex32),
            ("config/.dev.vars", hex32),
            ("scripts/env.sh", hex64_a),
            ("deploy/workflow.yml", hex32),
        }
        self.assertEqual(expected - flagged, set())
        # Each rotation member is allowlisted on its own: the fixture is excused, its neighbour is not.
        self.assertNotIn(("src/rotation_fixture_first.ts", fixture), flagged)

    def test_worker_secret_typed_list_item_and_spaced_forms_are_detected(self):
        # Values built at runtime so no secret-shaped literal is committed.
        hex64_a, hex64_b = "0123456789abcdef" * 4, "fedcba9876543210" * 4
        hex32 = hex64_a[:32]
        hashed = hex64_a[:12] + "#" + hex64_a[12:33]
        snake = "_".join(["prod", "signing", "key", "2026", "alpha"])
        angled = "abc<def>ghi" + hex64_b[:13]
        fixture = "whsec_test_secret_9941"
        findings = self._scan_fixture({
            "src/typed.ts": f'const WEBHOOK_SECRET: string = "{hex64_a}";\n',
            "sdk/typed.py": f'WEBHOOK_SECRET: Final[str] = "{hex64_a}"\n',
            "deploy/compose.yml": (
                "environment:\n"
                f"  - TWILIO_AUTH_TOKEN={hex32}\n"
                f'  - "VAPI_WEBHOOK_SECRET={hex64_b}"\n'
            ),
            "config/.env": (
                f"WEBHOOK_SECRET={fixture}, {hex64_b}\n"
                f"TWILIO_AUTH_TOKEN={hashed}\n"
                f"VAPI_WEBHOOK_SECRET={hex32} # rotated\n"
            ),
            "src/snake.ts": f'const s = env.WEBHOOK_SECRET || "{snake}";\n',
            "src/angled.ts": f'const s = env.WEBHOOK_SECRET || "{angled}";\n',
        })
        flagged = {(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"}
        expected = {
            ("src/typed.ts", hex64_a),
            ("sdk/typed.py", hex64_a),
            ("deploy/compose.yml", hex32),
            ("deploy/compose.yml", hex64_b),
            ("config/.env", hex64_b),
            ("config/.env", hashed),
            ("config/.env", hex32),
            ("src/snake.ts", snake),
            ("src/angled.ts", angled),
        }
        self.assertEqual(expected - flagged, set())
        # The fixture in the spaced rotation list stays excused, and the comment is not part of the value.
        self.assertNotIn(("config/.env", fixture), flagged)
        self.assertFalse(any("rotated" in snippet for _, snippet in flagged))

    def test_worker_secret_escaped_prefixed_default_and_multiline_forms_are_detected(self):
        # Values built at runtime so no secret-shaped literal is committed.
        hex64, hex32 = "0123456789abcdef" * 4, "fedcba9876543210" * 2
        escaped = 'ab\\"' + hex64
        # A value with internal whitespace counts after a fallback. Named neutrally so CodeQL does not read
        # this fixture as a password written to disk by _scan_fixture.
        spaced_value = " ".join(["long-correct", "horse", "battery", "staple", "83!"])
        findings = self._scan_fixture({
            "src/escaped.ts": f'const s = env.WEBHOOK_SECRET || "{escaped}";\n',
            "sdk/prefixed.py": (
                f'key = os.getenv("WEBHOOK_SECRET", b"{hex64}")\n'
                f'raw = os.getenv("TWILIO_AUTH_TOKEN") or r"{hex32}"\n'
            ),
            "src/raw.ts": f"const s = env.VAPI_WEBHOOK_SECRET ?? String.raw`{hex64}`;\n",
            "Dockerfile": f"ENV NODE_ENV=production TWILIO_AUTH_TOKEN={hex32}\n",
            "scripts/env.sh": (
                f"export NODE_ENV=production WEBHOOK_SECRET={hex64}\n"
                f'export TWILIO_AUTH_TOKEN="${{TWILIO_AUTH_TOKEN:-{hex32}}}"\n'
                f': "${{VAPI_WEBHOOK_SECRET:={hex64}}}"\n'
            ),
            # The name on the right-hand side must not let an unquoted match swallow the fallback.
            "sdk/settings.py": f'WEBHOOK_SECRET = settings.WEBHOOK_SECRET or "{hex64}"\n',
            "src/spaced.ts": f'const s = env.VAPI_WEBHOOK_SECRET || "{spaced_value}";\n',
            "src/multiline.ts": f"const s = env.WEBHOOK_SECRET ||\n  \"{hex64}\";\n",
            "sdk/multiline.py": f'TOKEN = os.getenv(\n    "TWILIO_AUTH_TOKEN",\n    "{hex32}",\n)\n',
        })
        flagged = {(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"}
        expected = {
            ("src/escaped.ts", escaped),
            ("sdk/prefixed.py", hex64),
            ("sdk/prefixed.py", hex32),
            ("src/raw.ts", hex64),
            ("Dockerfile", hex32),
            ("scripts/env.sh", hex64),
            ("scripts/env.sh", hex32),
            ("sdk/settings.py", hex64),
            ("src/spaced.ts", spaced_value),
            ("src/multiline.ts", hex64),
            ("sdk/multiline.py", hex32),
        }
        self.assertEqual(expected - flagged, set())
        # A multi-line match is reported on the line that holds the value.
        lines = {f.file_path: f.line_num for f in findings if f.rule_id == "worker_secret_literal"}
        self.assertEqual(lines["src/multiline.ts"], 2)
        self.assertEqual(lines["sdk/multiline.py"], 3)
        # `export ...=${X:-...}` unquoted yields the default once, not once per pass.
        unquoted_default = self._scan_fixture({"scripts/a.sh": f"export WEBHOOK_SECRET=${{WEBHOOK_SECRET:-{hex64}}}\n"})
        self.assertEqual([f.snippet for f in unquoted_default if f.rule_id == "worker_secret_literal"], [hex64])

    def test_worker_secret_logical_assignment_multi_assignment_and_provisioning_forms_are_detected(self):
        # Values built at runtime so no secret-shaped literal is committed.
        hex64, hex32 = "0123456789abcdef" * 4, "fedcba9876543210" * 2
        hex32b = "a1b2c3d4e5f60718" * 2
        percent = "%" + "Rk7vQ2mXz9LpW4nB8cTy"
        findings = self._scan_fixture({
            "src/logical.ts": (
                f'env.WEBHOOK_SECRET ??= "{hex64}";\n'
                f'process.env.TWILIO_AUTH_TOKEN ||= "{hex32}";\n'
            ),
            "src/percent.ts": f'const s = env.VAPI_WEBHOOK_SECRET || "{percent}";\n',
            # Every assignment on the line is judged, not only the last one.
            "Dockerfile": (
                f"ENV TWILIO_AUTH_TOKEN={hex32} VAPI_WEBHOOK_SECRET=${{VAPI_WEBHOOK_SECRET}}\n"
                f"ENV WEBHOOK_SECRET {hex64}\n"
            ),
            "scripts/env.sh": f"export TWILIO_AUTH_TOKEN={hex32b} WEBHOOK_SECRET={hex64}\n",
            "scripts/run.sh": (
                f"docker run -e TWILIO_AUTH_TOKEN={hex32} pipefish/edge:latest\n"
                f"docker run --env=VAPI_WEBHOOK_SECRET={hex64} pipefish/edge:latest\n"
                f"echo {hex32b} | npx wrangler secret put TWILIO_AUTH_TOKEN\n"
            ),
            "docs/setup.md": f"printf '%s' '{hex64}' | wrangler secret put WEBHOOK_SECRET\n",
        })
        flagged = {(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"}
        expected = {
            ("src/logical.ts", hex64),
            ("src/logical.ts", hex32),
            ("src/percent.ts", percent),
            ("Dockerfile", hex32),
            ("Dockerfile", hex64),
            ("scripts/env.sh", hex32b),
            ("scripts/env.sh", hex64),
            ("scripts/run.sh", hex32),
            ("scripts/run.sh", hex64),
            ("scripts/run.sh", hex32b),
            ("docs/setup.md", hex64),
        }
        self.assertEqual(expected - flagged, set())

    def test_worker_secret_after_a_quoted_hash_is_detected(self):
        # A `#` inside quotes is part of the value, not the start of a comment.
        hex64, hex32 = "0123456789abcdef" * 4, "fedcba9876543210" * 2
        findings = self._scan_fixture({
            "scripts/env.sh": (
                f'export LABEL="release #42" TWILIO_AUTH_TOKEN={hex32}\n'
                f"export LABEL='build #7' WEBHOOK_SECRET={hex64}\n"
            ),
            # Without escape handling the `\"` would close the quote and turn ` #1"...` into a comment.
            "scripts/escaped.sh": f'export LABEL="a \\" #1" VAPI_WEBHOOK_SECRET={hex32}\n',
            "Dockerfile": f'ENV LABEL="pipefish #edge" WEBHOOK_SECRET={hex64}\n',
        })
        flagged = {(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"}
        expected = {
            ("scripts/env.sh", hex32),
            ("scripts/env.sh", hex64),
            ("scripts/escaped.sh", hex32),
            ("Dockerfile", hex64),
        }
        self.assertEqual(expected - flagged, set())

        # A comment that starts after the closing quote is still a comment.
        clean = self._scan_fixture({
            "scripts/env.sh": 'export LABEL="release #42"  # WEBHOOK_SECRET=see-the-rotatio' + 'n-runbook-first\n',
        })
        self.assertEqual([f.snippet for f in clean if f.rule_id == "worker_secret_literal"], [])

    def test_worker_secret_rules_only_exempt_values_built_as_fixtures(self):
        # A fixture marker counts only at the start of a value (after an optional `whsec_`). Inside a
        # value it is just part of a credential, so these must be flagged like their `live_` twins.
        # Values built at runtime so no secret-shaped literal is committed.
        tail = "q8W4y9Z2m5X7p3N6"
        real = {
            "prod_test": "prod_test_" + tail,
            "example": "acmeexample" + tail.upper(),
            "whsec": "whsec_" + "prod_test_" + tail,
            "mock": "live_mock_" + tail,
        }
        findings = self._scan_fixture({
            "src/fallbacks.ts": (
                f'const a = env.TWILIO_AUTH_TOKEN || "{real["prod_test"]}";\n'
                f'const b = env.WEBHOOK_SECRET || "{real["example"]}";\n'
                f'const c = signer || "{real["whsec"]}";\n'
            ),
            "scripts/env.sh": f"export VAPI_WEBHOOK_SECRET={real['mock']}\n",
        })
        flagged = {(f.rule_id, f.snippet) for f in findings}
        expected = {
            ("worker_secret_literal", real["prod_test"]),
            ("worker_secret_literal", real["example"]),
            ("webhook_signing_secret_literal", real["whsec"]),
            ("worker_secret_literal", real["mock"]),
        }
        self.assertEqual(expected - flagged, set())

        fixtures = self._scan_fixture({
            "src/fixtures.ts": (
                f'const a = env.TWILIO_AUTH_TOKEN || "test_twilio_token_{tail}";\n'
                f'const b = env.WEBHOOK_SECRET || "Mock_webhook_secret_{tail}";\n'
                f'const c = signer || "whsec_test_secret_{tail}";\n'
                f'const d = signer || "whsec_sample_secret_{tail}";\n'
            ),
        })
        self.assertEqual(
            [f.snippet for f in fixtures if f.rule_id in ("worker_secret_literal", "webhook_signing_secret_literal")], [])

    # Credential-shaped values for the vendor and keyword rules, assembled at runtime so that no
    # secret-shaped literal is committed. `_fill` pads a prefix to an exact length with alphanumerics.
    _ALNUM = "Q7w2R9t4Z1x8K3m6"

    def _fill(self, head, length, alphabet=None):
        return (head + (alphabet or self._ALNUM) * 16)[:length]

    def test_marker_inside_a_value_does_not_exempt_it_from_any_rule(self):
        # The old substring allowlist skipped any value containing `test_`, `mock_`, `example`, ...
        # anywhere. A real key that happens to contain one must be reported like its twin without it.
        upper = "Q7W2R9T4Z1X8K3M6"
        real = {
            "pipefish_api_key": self._fill("prod" + "_test_", 32),
            "pipefish_webhook_secret": self._fill("live" + "_mock_", 32),
            "openai_api_key": "sk" + "-" + self._fill("Qw" + "example", 48),
            "anthropic_api_key": "sk" + "-ant-" + self._fill("api03-" + "test_", 40),
            "mistral_api_key": "mk" + "-" + self._fill("Example", 32),
            "aws_access_key": "AK" + "IA" + self._fill("EXAMPLE", 16, upper),
            "google_cloud_api_key": "AI" + "za" + self._fill("Sy" + "_demo_", 35),
            "github_pat": "gh" + "p_" + self._fill("Rk7" + "test_", 36),
            "slack_token": "xo" + "xb-" + self._fill("1234" + "example", 30),
            "stripe_api_key": "sk" + "_live_" + self._fill("Example", 24),
            "lemon_squeezy_secret": self._fill("live" + "_placeholder_", 32),
        }
        # Keyword rules need their keyword in front of the value; the YAML key each one is written under.
        # Both files are built by iterating the samples, not by looking values up by name, so CodeQL's
        # sensitive-name heuristic does not read these synthetic fixtures as stored credentials.
        keyword_rules = {
            "pipefish_api_key": "pipefish_api_key",
            "pipefish_webhook_secret": "webhook_secret",
            "lemon_sque" + "ezy_secret": "lemonsqueezy_secret",
        }
        findings = self._scan_fixture({
            "src/keys.ts": "".join(
                f'const {rule} = "{value}";\n' for rule, value in real.items() if rule not in keyword_rules
            ),
            "config/app.yml": "".join(
                f'{keyword_rules[rule]}: "{value}"\n' for rule, value in real.items() if rule in keyword_rules
            ),
        })
        flagged = {(f.rule_id, f.snippet) for f in findings}
        self.assertEqual(set(real.items()) - flagged, set())

        # Stripe test-mode keys are live credentials for the account's test mode, not fixtures.
        test_mode = self._scan_fixture({"src/billing.ts": f'const k = "{"sk" + "_test_" + self._fill("", 24)}";\n'})
        self.assertEqual([f.rule_id for f in test_mode], ["stripe_api_key"])

    def test_documentation_fixtures_and_marker_prefixed_values_stay_exempt(self):
        tail = "q8W4y9Z2m5X7p3N6q8W4y9Z2"
        findings = self._scan_fixture({
            # AWS's documented example credentials end in EXAMPLE / EXAMPLEKEY.
            "docs/aws.md": (
                "aws_access_key_id = " + "AK" + "IAIOSFODNN7" + "EXAMPLE\n"
                "aws_access_key_id = " + "AK" + "IAI44QH8DHB" + "EXAMPLE\n"
                "aws_secret_access_key = " + "wJalrXUtnFEMI/K7MDENG/bPxRfiCY" + "EXAMPLEKEY\n"
            ),
            # A marker at the start of the value, after the vendor prefix where there is one.
            "src/fixtures.ts": (
                f'const a = "{"sk" + "-ant-" + "test_" + tail}";\n'
                f'const b = "{"AI" + "za" + self._fill("example_" + tail, 35)}";\n'
                f'const c = "{"gh" + "p_" + "mock_" + tail + tail}";\n'
                f'const d = "{"github" + "_pat_" + self._fill("dummy_" + tail * 4, 82)}";\n'
            ),
            "config/app.yml": (
                f'pipefish_api_key: "test_{tail}"\n'
                f'webhook_secret: "demo_{tail}"\n'
                f'lemonsqueezy_secret: "Mock_{tail}"\n'
            ),
        })
        self.assertEqual([(f.rule_id, f.snippet) for f in findings], [])

    def test_json_report_never_reveals_most_of_a_secret(self):
        short = "Zq7Lm2Xv9Rt4Kp8W" + "a1b2c3d4e5f6a7b"  # 31 characters
        long_ = "fedcba9876543210" * 2  # 32 characters
        for value in ("Zq7Lm2Xv9Rt4Kp8W", short):
            masked = SecretScanFinding("src/a.ts", 1, "worker_secret_literal", "CRITICAL", "d", value).to_dict()["masked_snippet"]
            self.assertEqual(masked, "[REDACTED]")
        masked = SecretScanFinding("src/a.ts", 1, "worker_secret_literal", "CRITICAL", "d", long_).to_dict()["masked_snippet"]
        self.assertEqual(masked, long_[:4] + "...[REDACTED]")
        self.assertNotIn(long_[-4:], masked)

    def test_worker_secret_references_comments_and_provisioning_from_env_are_not_flagged(self):
        findings = self._scan_fixture({
            "scripts/env.sh": (
                'export WEBHOOK_SECRET="$PIPEFISH_WEBHOOK_SECRET"\n'
                'export TWILIO_AUTH_TOKEN="%TWILIO_AUTH_TOKEN_VALUE%"\n'
                'export WEBHOOK_SECRET_FILE="$SECRETS_DIR/webhook.key"\n'
                "# WEBHOOK_SECRET=see-the-rotatio" + "n-runbook-first\n"
                "export NODE_ENV=production  # TWILIO_AUTH_TOKEN=see-the-rotation-runbook\n"
                'if [ -z "${WEBHOOK_SECRET:-}" ]; then echo "WEBHOOK_SECRET is required"; fi\n'
            ),
            "Dockerfile": (
                "ENV TWILIO_AUTH_TOKEN=${TWILIO_AUTH_TOKEN} VAPI_WEBHOOK_SECRET=${VAPI_WEBHOOK_SECRET}\n"
                "ENV WEBHOOK_SECRET $WEBHOOK_SECRET_FROM_BUILD_ARG\n"
            ),
            "README.md": 'echo "$WEBHOOK_SECRET" | npx wrangler secret put WEBHOOK_SECRET\n',
        })
        flagged = [(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"]
        self.assertEqual(flagged, [])

    def test_worker_secret_references_prose_and_error_messages_are_not_flagged(self):
        findings = self._scan_fixture({
            "scripts/env.sh": (
                'export WEBHOOK_SECRET="${WEBHOOK_SECRET}"\n'
                'export TWILIO_AUTH_TOKEN="${TWILIO_AUTH_TOKEN:-$FALLBACK_TWILIO_TOKEN}"\n'
                ': "${VAPI_WEBHOOK_SECRET:?missing-vapi-webhook-secret}"\n'
            ),
            # Descriptions keyed by the name, and prose defaults passed as arguments, are not values.
            "src/help.ts": 'const help = { WEBHOOK_SECRET: "HMAC key for the generic webhook receiver" };\n',
            "sdk/help.py": 'key = os.getenv("WEBHOOK_SECRET", "HMAC key used for signing")\n',
            "src/placeholder.ts": 'const WEBHOOK_SECRET = "your secret goes here";\n',
            "src/required.ts": 'const REQUIRED = [\n  "WEBHOOK_SECRET",\n  "TWILIO_AUTH_TOKEN",\n];\n',
        })
        flagged = [(f.file_path, f.snippet) for f in findings if f.rule_id == "worker_secret_literal"]
        self.assertEqual(flagged, [])

    def test_worker_secret_names_without_literal_values_are_not_flagged(self):
        findings = self._scan_fixture({
            "src/index.ts": (
                'const REQUIRED = ["WEBHOOK_SECRET", "TWILIO_AUTH_TOKEN", "VAPI_WEBHOOK_SECRET"];\n'
                'const secret = env.WEBHOOK_SECRET ?? "";\n'
                'const token = env.TWILIO_AUTH_TOKEN || process.env.TWILIO_AUTH_TOKEN;\n'
                'const vapi = env.VAPI_WEBHOOK_SECRET || env.WEBHOOK_SECRET;\n'
                'const lower = ["webhook_secret", "twilio_auth_token"];\n'
            ),
            "src/required.ts": (
                'const REQUIRED = ["WEBHOOK_SECRET", "TWILIO_AUTH_TOKEN", "TWILIO_ACCOUNT_SID"];\n'
                'const typed: string = env.WEBHOOK_SECRET ?? "";\n'
            ),
            "sdk/client.py": (
                'TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")\n'
                'key = os.environ["WEBHOOK_SECRET"].encode()\n'
                "WEBHOOK_SECRET: str = os.environ['WEBHOOK_SECRET']\n"
            ),
            # Unquoted right-hand sides in source code are expressions, not literals.
            "sdk/settings.py": (
                "webhook_secret = load_secret_from_vault()\n"
                "twilio_auth_token = settings.twilio_auth_token\n"
            ),
            "deploy/compose.yml": "environment:\n  - WEBHOOK_SECRET=${WEBHOOK_SECRET}\n",
            "deploy/workflow.yml": "env:\n  WEBHOOK_SECRET: ${{ secrets.WEBHOOK_SECRET }}\n",
            "config/.dev.vars.example": (
                "WEBHOOK_SECRET=${WEBHOOK_SECRET}\n"
                'TWILIO_AUTH_TOKEN="<your-twilio-auth-token>"\n'
                "VAPI_WEBHOOK_SECRET=your-vapi-webh" + "ook-secret-here\n"
                "TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n"
            ),
            "docs/secrets.md": 'VAPI_WEBHOOK_SECRET: "Shared secret Vapi sends in X-Vapi-Secret"\n',
            "README.md": "Set `WEBHOOK_SECRET` to `new_secret,old_secret` while rotating.\n",
        })
        self.assertEqual([f for f in findings if f.rule_id == "worker_secret_literal"], [])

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

    def test_scan_covers_tests_directory(self):
        # Regression (F-05): scan() used to blanket-skip every path containing tests/,
        # examples/ or postman/, so a real secret committed under tests/ was never judged
        # against the rules. A secret-shaped literal under a tests/ path must be reported.
        # The value is assembled at runtime so this file stays free of the literal.
        aws_key = "AK" + "IA" + "Q7W2R9T4Z1X8K3M6"
        findings = self._scan_fixture({
            "tests/helper.ts": f'const k = "{aws_key}";\n',
        })
        flagged = {(f.file_path, f.rule_id, f.severity) for f in findings}
        self.assertIn(("tests/helper.ts", "aws_access_key", "CRITICAL"), flagged)

    def test_runtime_assembled_test_fixtures_are_not_flagged(self):
        # The suites keep secret-shaped values out of committed source by assembling them
        # at runtime (concatenation / join), which is how the fixtures in this file,
        # test_webhook_verifier.py and the JS suites are written. Scanning a tests/ tree
        # whose fixtures use that pattern must report no CRITICAL findings.
        findings = self._scan_fixture({
            "tests/test_webhook_verifier.py": 'primary_secret = "whsec_" + "runtime_assembled_value_0123456789"\n',
            "tests/helper.js": "const s = ['whsec', 'runtime_assembled'].join('_');\n",
        })
        self.assertEqual([f for f in findings if f.severity == "CRITICAL"], [])

if __name__ == "__main__":
    unittest.main()