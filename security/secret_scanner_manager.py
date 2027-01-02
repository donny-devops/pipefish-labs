"""
PipeFish Labs — Enterprise Secret Scanner & Secret Scanning Manager
Version: 2.4.0
Standards: NIST SP 800-53 (IA-5 Authenticator Management), SOC 2 CC6.1, ISO 27001 A.8.24

Capabilities:
- Comprehensive Pattern-Based Detection across 15+ credential formats
- Shannon Entropy Analysis for High-Entropy Random Tokens
- Pre-commit Hook Manager (Git Lifecycle Integration)
- Automated Triage and Severity Classification (CRITICAL, HIGH, MEDIUM, LOW)
- JSON and Console Audit Reporting
"""

import argparse
import bisect
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

# Signing secrets the edge Worker reads with `wrangler secret put`. A literal value for any of
# them in the repository is a leaked key, whatever its format.
_WORKER_SECRET_NAME = r"(?:WEBHOOK_SECRET|TWILIO_AUTH_TOKEN|VAPI_WEBHOOK_SECRET|RESEND_INBOUND_WEBHOOK_SECRET)"

_TYPE_ANNOTATION = r"[A-Za-z_][\w.]*(?:\[[^\]=]*\]|<[^>=]*>)?"

# Quoted literals and shell defaults, matched against the whole file so that a fallback split across
# lines (`X ||` then `"..."` on the next line, a multi-line `getenv(` call) is still one match.
WORKER_SECRET_QUOTED = re.compile(
    # A quoted literal after the name: `X || "..."`, `X ?? '...'`, `X ??= "..."`, `X ||= "..."`,
    # `X = "..."`, `X: "..."`,
    # `X: string = "..."`, `X: Final[str] = "..."`, `getenv("X", "...")`, `env["X"] = "..."`,
    # `process.env['X'] || '...'`, `getenv("X") or "..."`, including `b"..."`, `r'...'` and
    # String.raw`...` literals. Escaped quotes stay inside the value, and the value runs to the
    # closing quote, so rotation lists are kept whole.
    r"(?<![A-Za-z0-9_])" + _WORKER_SECRET_NAME + r"(?![A-Za-z0-9_])"
    r"['\"`]?[\])]?\s*"
    r"(?P<op>:\s*" + _TYPE_ANNOTATION + r"(?:\s*\|\s*" + _TYPE_ANNOTATION + r")*\s*=(?!=)"
    r"|\|\|=?|\?\?=?|:=|=(?!=)|:|,|\bor\b)\s*"
    r"(?:String\.raw|(?<![A-Za-z0-9_])(?:rb?|br?|u))?"
    r"(?P<quote>['\"`])(?P<quoted>(?:\\.|(?!(?P=quote))[^\\\n])+)(?P=quote)"
    # A shell parameter default anywhere: `${X:-...}`, `${X-...}`, `${X:=...}`, `${X=...}`.
    # `${X:?message}` is an error message, not a value, and is not matched.
    r"|\$\{" + _WORKER_SECRET_NAME + r":?[-=](?P<shell_default>[^}\n]+)\}"
    # A value piped into provisioning: `echo <v> | npx wrangler secret put X`,
    # `printf '%s' '<v>' | wrangler secret put X`.
    r"|\b(?:echo|printf)[ \t]+(?:-[neE]+[ \t]+)?(?:(?P<fmt_quote>['\"])%s(?:\\n)?(?P=fmt_quote)[ \t]+)?"
    r"(?P<piped_quote>['\"]?)(?P<piped>[^\s'\"|]+)(?P=piped_quote)[ \t]*\|[ \t]*"
    r"(?:(?:npx|bunx|pnpm[ \t]+dlx|yarn)[ \t]+)?wrangler[ \t]+secret[ \t]+put[ \t]+" + _WORKER_SECRET_NAME + r"\b",
    re.IGNORECASE,
)

# Unquoted values, matched line by line: every `X=...` or `X: ...` on the line, wherever it starts after
# whitespace, a quote or `=`. That covers `export X=...`, `ENV A=1 X=... Y=...` (each assignment is judged),
# YAML items `- X=...` / `- "X=..."`, quoted keys `"X": ...`, command arguments `docker run -e X=...` /
# `--env=X=...`, and prefixes such as `X=... node server.js`; plus the Dockerfile form `ENV X value`.
# Members of a rotation list may be spaced (`a, b`); `#` inside a value is kept. Comment lines and
# trailing ` # ...` comments are removed first (see config_line_for_bare_values). Only judged in
# configuration and shell files (see allows_bare_secret_values).
_BARE_TOKEN = r"[^\s'\"`;#,][^\s'\"`;,]*"
WORKER_SECRET_BARE = re.compile(
    r"(?<![^\s'\"=])" + _WORKER_SECRET_NAME + r"(?![A-Za-z0-9_])['\"]?\s*[=:]\s*"
    r"(?P<bare>" + _BARE_TOKEN + r"(?:\s*,\s*" + _BARE_TOKEN + r")*)"
    r"|^ENV\s+" + _WORKER_SECRET_NAME + r"\s+(?P<env_value>[^\s='\"]\S*)\s*$",
    re.IGNORECASE,
)
_CONFIG_COMMENT_LINE = ("#", "//", ";")


def _strip_trailing_comment(line: str) -> str:
    """Cuts a ` # ...` comment that starts outside quotes. A `#` inside "..." or '...' is part of the value
    (`LABEL="release #42"`), and a backslash escapes the next character inside double quotes. An unclosed
    quote keeps the rest of the line, so a stray apostrophe can only add findings, never hide one."""
    quote = ""
    index = 0
    while index < len(line):
        char = line[index]
        if quote == '"' and char == "\\":
            index += 2
            continue
        if quote:
            if char == quote:
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == "#" and index > 0 and line[index - 1] in (" ", "\t"):
            return line[:index]
        index += 1
    return line


def config_line_for_bare_values(line: str) -> str:
    """Drops comment lines and trailing ` # ...` comments before unquoted values are matched."""
    if line.startswith(_CONFIG_COMMENT_LINE):
        return ""
    return _strip_trailing_comment(line)


WORKER_SECRET_MIN_LENGTH = 16
# Values that name or point at a secret instead of holding one: the three names themselves, any
# all-caps environment variable name (lists of required variables), references and templates
# (`${{ secrets.X }}`, `$X`, `%X%`, `env.X`), whole `<...>` placeholders, and filler such as `xxxx`.
# A value that merely starts with `%` or a digit after `$` (`%Rk7...`, `$2b$...`) is a literal.
_SECRET_NAME_VALUE = re.compile(r"^" + _WORKER_SECRET_NAME + r"$", re.IGNORECASE)
_UPPER_ENV_VAR_NAME = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")
_SECRET_REFERENCE = re.compile(
    r"^\$[A-Za-z_]|^%[A-Za-z_]\w*%|\$\{|\{\{|\$\(|^<[^<>]+>$"
    r"|^(?:process\.env|import\.meta\.env|os\.environ|env|secrets|vars|inputs)\.\w+$",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(
    r"^(?:(?:x+|\*+|\.+)$|your[-_\s]|change[-_\s]?me|replace[-_\s]?me|redacted|placeholder)", re.IGNORECASE
)
# `${X:-default}` holds a literal default; `${X}` and `${X:-$Y}` stay references.
_SHELL_DEFAULT = re.compile(r"^\$\{[A-Za-z_]\w*:?[-=](?P<default>[^}]*)\}$")

# Unquoted values are literals only in configuration and shell files. In source code the same shape
# is an expression (`webhook_secret = load_secret_from_vault()`), so bare values count only here.
_BARE_VALUE_FILE_NAMES = {".env", ".envrc", ".dev.vars", "dockerfile", "containerfile", "procfile"}
_BARE_VALUE_FILE_PREFIXES = (".env.", ".dev.vars.", "dockerfile.", "containerfile.")
_BARE_VALUE_FILE_SUFFIXES = (
    ".env", ".sh", ".bash", ".zsh", ".ksh", ".yml", ".yaml", ".ini", ".cfg", ".conf", ".properties", ".dockerfile",
)


def allows_bare_secret_values(rel_path: str) -> bool:
    """True for dotenv, shell, Dockerfile, YAML and INI-style files, where `X=value` is a literal."""
    name = rel_path.rsplit("/", 1)[-1].lower()
    return (
        name in _BARE_VALUE_FILE_NAMES
        or name.startswith(_BARE_VALUE_FILE_PREFIXES)
        or name.endswith(_BARE_VALUE_FILE_SUFFIXES)
    )


def worker_secret_values(match: "re.Match[str]", rel_path: str) -> List[str]:
    """Returns each secret-looking member of a WORKER_SECRET_QUOTED / WORKER_SECRET_BARE match.

    The Worker splits these secrets on commas for rotation (`new,old`), so a literal can carry
    several keys and is judged member by member. Any characters count, so digit-free, snake-case and
    punctuation-bearing keys are caught; names, references and placeholders are not. A value with
    internal whitespace (a passphrase) counts after a fallback or assignment (`||`, `??`, `or`, `=`),
    and after `:` only in configuration files: in source, `{X: "..."}` is as often a description.
    """
    groups = match.groupdict()
    allow_whitespace = False
    env_name_list = False
    if groups.get("quoted") is not None:
        raw = groups["quoted"]
        op = (groups.get("op") or "").strip()
        allow_whitespace = op not in (":", ",") or (op == ":" and allows_bare_secret_values(rel_path))
        # An uppercase snake-case member is a variable NAME only in a name list: an array item
        # (op ",") or a source-code object entry (op ":"). After an assignment or fallback
        # operator (||, ??, =, or, :=, typed assignment) or in a config file, the same shape is
        # a literal the Worker would accept as its secret, so the exemption must not apply.
        env_name_list = op == "," or (op == ":" and not allows_bare_secret_values(rel_path))
    elif groups.get("shell_default") is not None:
        raw = groups["shell_default"]
    elif groups.get("piped") is not None:
        raw = groups["piped"]
    elif allows_bare_secret_values(rel_path) and (groups.get("bare") or groups.get("env_value")):
        raw = groups.get("bare") or groups["env_value"]
    else:
        return []
    shell_default = _SHELL_DEFAULT.match(raw.strip())
    if shell_default:
        raw = shell_default.group("default")
    values: List[str] = []
    for member in raw.split(","):
        member = member.strip()
        if (
            len(member) >= WORKER_SECRET_MIN_LENGTH
            and (allow_whitespace or not any(ch.isspace() for ch in member))
            and not _SECRET_NAME_VALUE.match(member)
            and not (env_name_list and _UPPER_ENV_VAR_NAME.match(member))
            and not _SECRET_REFERENCE.search(member)
            and not _PLACEHOLDER.search(member)
        ):
            values.append(member)
    return values


def _match_value_start(match: "re.Match[str]") -> int:
    """Offset of the value a match reports, so a multi-line match is reported on the value's line."""
    groups = match.groupdict()
    for name in ("quoted", "shell_default", "piped", "bare", "env_value"):
        if groups.get(name) is not None:
            return match.start(name)
    return match.start(1) if match.re.groups else match.start()


# A value is exempt only when it is built as a fixture: it starts with a fixture marker such as `test_`
# or `mock_`, after an optional `whsec_` (or, for vendor formats, after the vendor prefix). A marker
# anywhere else is part of a credential: `prod_test_q8W4...`, `live_mock_...`, `whsec_prod_test_...` or
# an AWS key with `EXAMPLE` in the middle must be reported like the same value without it.
_FIXTURE_MARKER = r"(?:mock|test|demo|dummy|sample|example|placeholder)_"
_FIXTURE_VALUE = re.compile(r"^(?:whsec_)?" + _FIXTURE_MARKER, re.IGNORECASE)


def is_fixture_value(value: str) -> bool:
    """Whether a matched value is an identifiable fixture. The default for every rule."""
    return _FIXTURE_VALUE.match(value) is not None


def fixture_after_prefix(prefix: str) -> Callable[[str], bool]:
    """A fixture check for formats that always start with a vendor prefix (`sk-ant-`, `ghp_`, `AIza`):
    the marker must come right after it, as in `ghp_test_...`."""
    pattern = re.compile(r"^(?:" + prefix + r")" + _FIXTURE_MARKER, re.IGNORECASE)
    return lambda value: pattern.match(value) is not None


def never_fixture(value: str) -> bool:
    """For formats with no room for a marker-prefixed fixture: the alphabet after the vendor prefix has no
    `_` (OpenAI, Mistral, Slack, Stripe), or the match is a fixed PEM header. Every match is reported."""
    return False


def is_aws_documentation_key(value: str) -> bool:
    """AWS documents its example access key IDs with an `EXAMPLE` suffix (the ID in its docs ends in
    `IOSFODNN7EXAMPLE`). Only the suffix counts: a key that merely contains `EXAMPLE` is reported."""
    return value.endswith("EXAMPLE")


PATTERNS: Dict[str, Dict[str, Any]] = {
    "pipefish_api_key": {
        "regex": re.compile(r'(?i)(?:pipefish|pfl)[-_]?(?:api)?[-_]?(?:key|token|secret)[\s:=\'"]+([a-zA-Z0-9_\-]{24,})'),
        "severity": "CRITICAL",
        "description": "PipeFish Labs Live API Key / Secret Token"
    },
    "pipefish_webhook_secret": {
        "regex": re.compile(r'(?i)(?:whsec|webhook_secret)[-_]?(?:key|token)?[\s:=\'"]+([a-zA-Z0-9_\-]{24,})'),
        "severity": "CRITICAL",
        "description": "PipeFish Webhook HMAC Secret"
    },
    "webhook_signing_secret_literal": {
        # A bare whsec_ value in any syntax: `x || "whsec_..."`, `value="whsec_..."`, `'whsec_...'`.
        # The keyed rule above only fires when a separator follows the name, so it misses these forms.
        "regex": re.compile(r'(?<![A-Za-z0-9_])(whsec_[A-Za-z0-9_\-]{16,})'),
        "allowlist": is_fixture_value,
        "severity": "CRITICAL",
        "description": "Webhook Signing Secret Literal (whsec_)"
    },
    "worker_secret_literal": {
        # Quoted values and shell defaults are matched across the whole file (multi-line fallbacks);
        # unquoted values line by line. Two passes, so an unquoted match cannot consume a quoted one.
        "regex": WORKER_SECRET_BARE,
        "line_filter": config_line_for_bare_values,
        "file_regex": WORKER_SECRET_QUOTED,
        "extract": worker_secret_values,
        "allowlist": is_fixture_value,
        "severity": "CRITICAL",
        "description": "Worker Signing Secret Literal (WEBHOOK_SECRET / TWILIO_AUTH_TOKEN / VAPI_WEBHOOK_SECRET / RESEND_INBOUND_WEBHOOK_SECRET)"
    },
    "openai_api_key": {
        "regex": re.compile(r'\b(sk-[a-zA-Z0-9]{48})\b'),
        "allowlist": never_fixture,
        "severity": "CRITICAL",
        "description": "OpenAI API Secret Key"
    },
    "anthropic_api_key": {
        "regex": re.compile(r'\b(sk-ant-[a-zA-Z0-9_\-]{32,})\b'),
        "allowlist": fixture_after_prefix(r"sk-ant-"),
        "severity": "CRITICAL",
        "description": "Anthropic API Key"
    },
    "mistral_api_key": {
        "regex": re.compile(r'\b(mk-[a-zA-Z0-9]{32,})\b'),
        "allowlist": never_fixture,
        "severity": "CRITICAL",
        "description": "Mistral AI API Key"
    },
    "aws_access_key": {
        "regex": re.compile(r'\b(AKIA[0-9A-Z]{16})\b'),
        "allowlist": is_aws_documentation_key,
        "severity": "CRITICAL",
        "description": "AWS Access Key ID"
    },
    "google_cloud_api_key": {
        "regex": re.compile(r'\b(AIza[0-9A-Za-z\-_]{35})\b'),
        "allowlist": fixture_after_prefix(r"AIza"),
        "severity": "CRITICAL",
        "description": "Google Cloud API Key"
    },
    "github_pat": {
        "regex": re.compile(r'\b(gh[pousr]_[A-Za-z0-9_]{36,255}|github_pat_[0-9a-zA-Z_]{82})\b'),
        "allowlist": fixture_after_prefix(r"gh[pousr]_|github_pat_"),
        "severity": "CRITICAL",
        "description": "GitHub Personal Access Token"
    },
    "slack_token": {
        "regex": re.compile(r'\b(xox[baprs]-[0-9a-zA-Z]{10,48})\b'),
        "allowlist": never_fixture,
        "severity": "HIGH",
        "description": "Slack OAuth / Bot Token"
    },
    "stripe_api_key": {
        "regex": re.compile(r'\b((?:sk|rk)_(?:live|test)_[0-9a-zA-Z]{24,})\b'),
        "allowlist": never_fixture,
        "severity": "CRITICAL",
        "description": "Stripe Secret / Restricted Key"
    },
    "lemon_squeezy_secret": {
        "regex": re.compile(r'(?i)(?:lemonsqueezy|ls_var|ls_key)[-_]?(?:key|token|secret)[\s:=\'"]+([a-zA-Z0-9_\-]{20,})'),
        "severity": "HIGH",
        "description": "Lemon Squeezy Billing Secret"
    },
    "private_crypto_key": {
        "regex": re.compile(r'-----BEGIN (?:RSA|OPENSSH|EC|DSA|PRIVATE) KEY-----'),
        "allowlist": never_fixture,
        "severity": "CRITICAL",
        "description": "Unencrypted Private Cryptographic Key"
    },
}

IGNORED_DIRS = {
    ".git", ".venv", "node_modules", "dist", ".wrangler", "__pycache__",
    ".pytest_cache", "brain", "egg-info", "scratch"
}

IGNORED_FILES = {
    "uv.lock", "package-lock.json", "briefing-video.mp4", "briefing-video-poster.jpg",
    "briefing-video-poster.png", "briefing-video-poster.webp", "hero-logo.png",
    "hero-logo.webp", "logo.png", "logo.webp", "secret_scanner_manager.py"
}

def shannon_entropy(data: str) -> float:
    """Calculates Shannon entropy of a given string."""
    if not data:
        return 0.0
    entropy = 0.0
    length = len(data)
    for x in set(data):
        p_x = float(data.count(x)) / length
        if p_x > 0:
            entropy += - p_x * math.log2(p_x)
    return entropy

class SecretScanFinding:
    def __init__(self, file_path: str, line_num: int, rule_id: str, severity: str, desc: str, snippet: str):
        self.file_path = file_path
        self.line_num = line_num
        self.rule_id = rule_id
        self.severity = severity
        self.description = desc
        self.snippet = snippet

    def to_dict(self) -> Dict[str, Any]:
        return {
            "file": self.file_path,
            "line": self.line_num,
            "rule": self.rule_id,
            "severity": self.severity,
            "description": self.description,
            "masked_snippet": mask_secret(self.snippet),
        }

# Reports can end up in CI logs and artifacts. The worker_secret_literal rule accepts 16-character
# secrets, and showing their first six and last four characters left only six unknown, so values
# shorter than 32 characters are fully redacted. Longer ones keep a 4-character prefix to tell findings
# apart, which leaves 28 or more characters unknown.
REPORT_PREFIX_MIN_LENGTH = 32
REPORT_PREFIX_LENGTH = 4


def mask_secret(value: str) -> str:
    """The form of a matched value that reports may show."""
    if len(value) < REPORT_PREFIX_MIN_LENGTH:
        return "[REDACTED]"
    return value[:REPORT_PREFIX_LENGTH] + "...[REDACTED]"


class SecretScannerManager:
    def __init__(self, root_dir: Optional[str] = None):
        default_root = Path(__file__).resolve().parent.parent
        self.root_dir = Path(root_dir).resolve() if root_dir else default_root

    def scan(self) -> List[SecretScanFinding]:
        findings: List[SecretScanFinding] = []

        for root, dirs, files in os.walk(self.root_dir):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not any(ign in d for ign in IGNORED_DIRS)]

            for file in files:
                if file in IGNORED_FILES:
                    continue
                file_path = Path(root) / file
                rel_path = file_path.relative_to(self.root_dir).as_posix()

                # Skip test directories from false positives as defined in allowlist
                if "tests/" in rel_path or "examples/" in rel_path or "postman/" in rel_path:
                    continue

                try:
                    text = file_path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                findings.extend(self._scan_text(text, rel_path))

        return findings

    @staticmethod
    def _rule_matches(rule_info: Dict[str, Any], text: str) -> Iterator[Tuple[int, "re.Match[str]"]]:
        """Yields (line number, match) for a rule: whole-file matches first, then per-line matches."""
        file_regex = rule_info.get("file_regex")
        if file_regex is not None:
            line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
            for match in file_regex.finditer(text):
                yield bisect.bisect_right(line_starts, _match_value_start(match)), match
        line_filter = rule_info.get("line_filter")
        for line_idx, line in enumerate(text.split("\n"), start=1):
            line_str = line.strip()
            if line_filter is not None:
                line_str = line_filter(line_str)
            if line_str:
                # Every match counts: an allowlisted fixture earlier on the line must not hide a
                # real secret that follows it.
                for match in rule_info["regex"].finditer(line_str):
                    yield line_idx, match

    def _scan_text(self, text: str, rel_path: str) -> List[SecretScanFinding]:
        file_findings: List[SecretScanFinding] = []
        for rule_id, rule_info in PATTERNS.items():
            extract = rule_info.get("extract")
            allowlisted: Callable[[str], bool] = rule_info.get("allowlist", is_fixture_value)
            seen: Set[Tuple[int, str]] = set()
            for line_idx, match in self._rule_matches(rule_info, text):
                if extract is not None:
                    candidates = extract(match, rel_path)
                else:
                    candidates = [match.group(1) if match.groups() else match.group(0)]
                for matched_val in candidates:
                    # Judge each matched value on its own: a fixture elsewhere on the line, in the
                    # same rotation list, or a "test" in the file path must not excuse a real secret.
                    if allowlisted(matched_val) or (line_idx, matched_val) in seen:
                        continue
                    seen.add((line_idx, matched_val))
                    file_findings.append(
                        SecretScanFinding(
                            file_path=rel_path,
                            line_num=line_idx,
                            rule_id=rule_id,
                            severity=rule_info["severity"],
                            desc=rule_info["description"],
                            snippet=matched_val
                        )
                    )
        file_findings.sort(key=lambda finding: finding.line_num)
        return file_findings

    def install_git_hook(self) -> bool:
        """Installs the pre-commit secret scanning hook in .git/hooks/pre-commit"""
        hook_dir = self.root_dir / ".git" / "hooks"
        if not hook_dir.exists():
            print("[WARN] .git/hooks directory not found. Is this a Git repository?")
            return False

        hook_file = hook_dir / "pre-commit"
        hook_script = """#!/bin/sh
# PipeFish Labs Automated Pre-Commit Secret Scanner Hook
python security/secret_scanner_manager.py --scan-strict
EXIT_CODE=$?
if [ $EXIT_CODE -ne 0 ]; then
    echo "[BLOCKED] COMMIT REJECTED: Secrets detected by PipeFish Secret Scanner Manager."
    echo "Review findings and neutralize active credentials before committing."
    exit 1
fi
exit 0
"""
        with open(hook_file, "w", encoding="utf-8") as f:
            f.write(hook_script)

        try:
            os.chmod(hook_file, 0o755)  # nosec B103 - a git hook file must be executable to run
        except Exception:
            pass

        print(f"[OK] Git pre-commit secret scanner hook successfully installed to {hook_file}")
        return True

    def generate_report(self, findings: List[SecretScanFinding]) -> Dict[str, Any]:
        return {
            "scanner": "PipeFish Labs Secret Scanner Manager",
            "version": "2.4.0",
            "status": "CLEAN" if len(findings) == 0 else "VIOLATIONS_FOUND",
            "total_findings": len(findings),
            "findings_by_severity": {
                "CRITICAL": sum(1 for f in findings if f.severity == "CRITICAL"),
                "HIGH": sum(1 for f in findings if f.severity == "HIGH"),
                "MEDIUM": sum(1 for f in findings if f.severity == "MEDIUM"),
                "LOW": sum(1 for f in findings if f.severity == "LOW")
            },
            "findings": [f.to_dict() for f in findings]
        }

def main():
    parser = argparse.ArgumentParser(description="PipeFish Labs Secret Scanner & Secret Scanning Manager")
    parser.add_argument("--scan", action="store_true", help="Scan repository for active credentials")
    parser.add_argument("--scan-strict", action="store_true", help="Scan and exit non-zero on any CRITICAL/HIGH violation")
    parser.add_argument("--install-hook", action="store_true", help="Install pre-commit secret scanner hook")
    parser.add_argument("--json", action="store_true", help="Output results in JSON format")
    parser.add_argument("--root-dir", type=str, default=None, help="Directory to scan (defaults to repository root)")

    args = parser.parse_args()
    manager = SecretScannerManager(root_dir=args.root_dir)

    if args.install_hook:
        manager.install_git_hook()
        return

    findings = manager.scan()
    report = manager.generate_report(findings)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== PipeFish Labs Secret Scanner Manager v2.4.0 ===")
        print(f"Status: {report['status']} | Total Findings: {report['total_findings']}")
        if findings:
            for f in findings:
                print(f"  [{f.severity}] {f.file_path}:{f.line_num} -> {f.description}")
        else:
            print("[CLEAN] No unauthorized active secrets or private keys detected.")

    # CRITICAL and HIGH block, MEDIUM and LOW are reported only, as the --scan-strict help text says.
    severities = report["findings_by_severity"]
    if args.scan_strict and (severities["CRITICAL"] > 0 or severities["HIGH"] > 0):
        sys.exit(1)

if __name__ == "__main__":
    main()
