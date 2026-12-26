# Changelog — PipeFish Labs

All notable changes to the PipeFish Labs autonomous multi-agent platform and SDK will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- **Services & Pricing (`/services-solutions/`)**: Rebuilt around three offers, Capture (AI receptionist and missed-call text-back), Recover (Revenue Recovery Engine) and Control (Operations Approval Desk), with Control Plane Lite included in every plan.
- **Pricing reset**: Replaced the Starter/Growth/Enterprise swarm tiers, price ranges and "unlimited" scope with setup fee + capped monthly plans (Capture $499, Capture + Recover $899, Operations $1,499, Custom from $2,500), founding setup pricing for the first five deployments, a module price table and starting prices for the advanced and custom catalog.
- **Booking drawer**: Consolidated the three copies (`/`, `/services-solutions/`, `/demo/`) into `assets/pfl-booking.js`, the single source of plan prices. A failed `/api/v1/leads` request now shows an error with a contact fallback instead of a fabricated confirmation.
- **Fit call**: The free 90-minute architecture audit CTAs now offer a free 20-minute fit call; custom work starts with a $750 paid discovery, credited toward implementation.
- **Chatbot pricing replies** (`index.html`, `src/index.ts`) quote the new plans.

### Security
- **Webhook authentication (`src/index.ts`)**: `POST /api/v1/webhooks/:agent_key` now requires a valid `X-PipeFish-Signature` on every request, verified before routing. Previously a request without the header skipped verification. The hard-coded fallback secret is gone, so the endpoint returns `503` until `WEBHOOK_SECRET` is set. The signature parser is now strict: a non-numeric timestamp used to slip past the 300 s replay window. Each `v1` must be 64 hex characters (case-insensitive, up to four for rotation), and comparison uses `crypto.subtle.verify`.
- **Lead email (`src/index.ts`)**: The plan name in the confirmation email comes from a server-side allowlist instead of the raw `tier` field, so request input never reaches the email HTML. The email now offers the 20-minute fit call and no longer claims PQC encryption.
- **SDK playground (`sdk/index.html`)** no longer pre-fills or collects a signing secret: the page loads third-party analytics, so the exported curl/Node/Python/Go snippets read `WEBHOOK_SECRET` from the caller's environment and sign the exact bytes they send.
- **Secret scanner** no longer allowlists the old default value and adds a CRITICAL `webhook_signing_secret_literal` rule, so a bare `whsec_…` literal (for example `x || "whsec_…"` or `value="whsec_…"`) fails `--scan-strict`. It also flags quoted literals assigned to or used as fallbacks for `WEBHOOK_SECRET`, `TWILIO_AUTH_TOKEN` and `VAPI_WEBHOOK_SECRET` (`worker_secret_literal`: quoted literals anywhere, including typed assignments, bracketed names such as `env["TWILIO_AUTH_TOKEN"]`, escaped quotes, `b"…"`/`r"…"`/String.raw literals, `??=`/`||=`, fallbacks split across lines and passphrases after `||`, `??`, `or` or `=`; shell defaults such as `${TWILIO_AUTH_TOKEN:-…}`; values piped into `wrangler secret put`; unquoted values, every assignment on a line (`ENV`/`export` lists, `docker run -e`, Dockerfile `ENV X value`; a `#` inside quotes does not start a comment), only in dotenv, shell, Dockerfile, YAML and INI-style files, so `x = load_secret()` in source is not flagged; digit-free, snake-case or punctuated values; comma-separated rotation lists judged member by member), checks every match on a line, and applies its mock allowlist to the matched value only, so a fixture elsewhere on the line, or a "test" in the file path, no longer hides a real secret. Both new rules exempt a value only when it starts with a fixture marker (`test_`, `mock_`, `demo_`, … after an optional `whsec_`), so `prod_test_…` is flagged like `prod_live_…`. `--json` reports redact matched values shorter than 32 characters completely and show at most a 4-character prefix of longer ones.
- **Voice webhooks verify the carrier (`/api/v1/webhooks/voice/twilio`, `/api/v1/webhooks/voice/vapi`)**: Twilio requests must carry a valid `X-Twilio-Signature` (HMAC-SHA1 over URL and sorted form parameters, or a signed `bodySHA256` for JSON), keyed with `TWILIO_AUTH_TOKEN`. A signed `bodySHA256` also decides how the body is parsed, whatever the unsigned `Content-Type` says. Because Twilio's signature does not separate names from values or fix the order of repeated values, a verified callback is routed only when it carries exactly one known `CallStatus` and one well-formed `CallSid`; otherwise the route answers `400` and logs `webhook.payload_rejected`. Vapi requests must present the server URL secret (`X-Vapi-Secret` or Bearer), compared in constant time against `VAPI_WEBHOOK_SECRET`. Both routes answer `503` while their secret is unset and `401` on a failed check. `scripts/verify_live_edge.{js,py}` sign when the secrets are exported and otherwise verify the fail-closed responses.
- **Generic receiver logging**: Fail-closed and rejected requests log structured `webhook.secret_unconfigured` / `webhook.signature_rejected` events with a request reference, and the 503 names the `npx wrangler secret put` remediation in the log only.
- **Governance scope**: `GOVERNANCE.md` §4.2 now limits the fail-closed claim to the routes that authenticate their callers.
- **Inbound mailhook verifies Resend (`/api/v1/mailhooks/inbound`)**: The route used to parse any JSON body and route it to an agent, so anyone who knew the URL could inject mail into the agent pipeline. It now accepts only Resend `email.received` webhooks carrying a valid Svix signature (`svix-id`, `svix-timestamp`, `svix-signature`: base64 HMAC-SHA256 over `<id>.<timestamp>.<raw body bytes>`, keyed with the decoded `whsec_` secret, compared with `crypto.subtle.verify`). Headers and the ±300 s replay window are checked before the body is read. It answers `503` while `RESEND_INBOUND_WEBHOOK_SECRET` is unset or not a valid `whsec_` value (logging `webhook.secret_unconfigured`, plus `webhook.secret_malformed` for a bad value), `401` on a failed check (`webhook.signature_rejected`), `200 IGNORED` for other signed Resend event types and `400` for a signed body that is not a Resend event. The old flat `{from, subject, text}` body is no longer accepted, and routing keys on the subject because Resend webhooks carry no message body; the LIV envelope now records `provider_email_id`. `GOVERNANCE.md` §4.2 lists the route as fail-closed. `scripts/verify_live_edge.{js,py}` gain a mailhook step that signs when `RESEND_INBOUND_WEBHOOK_SECRET` is exported. **Rollout:** set the secret on the Worker before deploying, or the route returns `503`.
- **Secret scanner** also flags literal values for `RESEND_INBOUND_WEBHOOK_SECRET` (`worker_secret_literal`).

### Removed
- ASaaS savings calculator (headcount-savings estimates) and the Lemon Squeezy checkout links tied to the retired tiers.
- Aggregate outcome claims ($240K average savings, 87%/78% reductions, 4.2x, 99.99%, $1.4M+) from the homepage and benefits page, replaced with offer facts.

### Added
- `tests/test_plan_catalog.py`: keeps the static plan table and JSON-LD in sync with `assets/pfl-booking.js` and blocks retired tiers and claims.
- `tests/pfl_booking.test.js`: drawer behaviour, including the failure path.
- `tests/worker_webhook_security.test.js`: webhook authentication (missing secret, missing, wrong or expired signature, rotation) and lead email plan allowlisting, run against the real Worker.
- `tests/mailhook_webhook_auth.test.js`: mailhook authentication against the real Worker (unset or malformed secret, missing, forged, altered, replayed and future-dated signatures, raw-byte verification, rotation, non-`email.received` events), pinned to the published Svix vector and to signatures from the official svix SDK.

## [2.4.0] — 2026-09-02

### Added
- **Native Mistral Handoffs**: Standardized 8-node asynchronous DAG state transitions to Mistral's native tool-call handoffs with persistent state and zero middleware routing overhead.
- **Managed MCP Connectors**: Deployed Model Context Protocol (MCP) servers for least-privilege scoping across Kubernetes (HPA autoscaling) and HashiCorp Vault enclaves.
- **Built-in Research & Audit Tools**: Added Mistral Document Library RAG tool & Websearch connector to the Research Agent and Code Interpreter Python sandbox to the Analysis Agent.
- **Reference MCP Server (`sdk/mcp_server.py`)**: Standard stdio JSON-RPC 2.0 server supporting `trigger_agent_graph`, `get_agent_spec`, `verify_enclave_status`, `k8s_autoscale_check`, `vault_lease_issue`, `ebpf_kernel_profile`, and `db_zdr_query`.
- **TypeScript / Node.js SDK (`sdk/pipefish_sdk.ts`)**: Type-safe client package `@pipefish-labs/sdk` with union typings for all 22 agent scenario graphs.
- **Unified CLI (`sdk/cli.py`)**: `pipefish` command line interface for graph simulation, MCP serving, webhook signature validation, and compliance audit reporting.
- **Cryptographic Webhook Verifier (`sdk/webhook_verifier.py`)**: HMAC-SHA256 signature verification with 300s timestamp drift replay protection.
- **Enterprise Helm Chart (`charts/pipefish-agent-mesh/`)**: Production Kubernetes deployment chart with non-root security context, read-only rootfs, and Cilium NetworkPolicy.
- **eBPF Falco Rules (`security/falco_rules.yaml`)**: Cloud-native runtime threat detection for Zero-Data Retention enclaves and PQC key protection.
- **Coraza WAF Configuration (`security/coraza_waf_rules.conf`)**: OWASP CRS inspection rules for agent webhook signatures and payload sizes.
- **AsyncAPI 3.0 Contract (`sdk/asyncapi.yaml`)**: Real-time streaming API specifications for NATS JetStream, Kafka, and WebSockets.
- **Terraform Infrastructure (`terraform/`)**: IaC templates for AWS Nitro Enclaves, VPC isolation, and automated KMS key rotation.
- **Interactive API Documentation Portal (`sdk/index.html`)**: Developer documentation hub matching PipeFish Labs design system.
- **Automated CI/CD Pipeline (9 Workflows)**:
  - CodeQL SAST Analysis
  - Gitleaks & Mistral API Key Secret Scanner
  - Trivy Container Security Scanner
  - Spectral OpenAPI 3.1 Linter
  - Lychee Site & Docs Link Checker
  - Python SDK Unit Test Suite
  - DOM & Media Integrity Verification
  - Google Lighthouse CWV & SEO Audit
  - SLSA Level 3 Build Provenance
