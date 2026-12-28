# Changelog — PipeFish Labs

All notable changes to the PipeFish Labs autonomous multi-agent platform and SDK will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security
- **Lead intake (`POST /api/v1/leads`)**: Moved to `src/leads.ts` and hardened.
  - The auto-confirmation to the submitted address is removed. It let anyone use the endpoint to send mail to third parties. The drawer shows the lead reference on screen instead.
  - Lead notifications go only to the team inbox (`LEADS_NOTIFY_TO`), as plain text with no HTML part. The subject carries only the plan name and lead ID.
  - Server-side validation: `name`, `email` and `company` are required, the email format is checked, every field has a length cap and control characters are rejected. `plan` is limited to `capture`, `capture-recover`, `operations` and `custom`.
  - Email local parts must be dot-separated atoms (no leading, trailing or repeated dots); phone numbers may start with a parenthesised area code. The request-controlled `source` path is stored but never logged.
  - Abuse controls: a site-origin check for browser callers, and Cloudflare Rate Limiting per IP (5/min) and per address (3/min, keyed on a SHA-256 of the address). Bodies are capped at 16 KiB and must be `application/json`.
  - Leads are written to D1 (`LEADS_DB`, schema in `db/d1/migrations/`) before success is returned. If D1 is unavailable, success requires the team notification to be accepted; otherwise the endpoint returns `503`. Success responses no longer carry the decorative `receipt_hash` or echo the submitted address.
  - Retention: lead rows are a documented contact-data exception to ZDR (`.github/copilot-instructions.md`). The scheduled handler deletes rows older than `LEADS_RETENTION_DAYS` (default 90, range 1–365), using `idx_leads_created_at` from new migration `0002_leads_retention_index.sql`. All five lead forms (booking drawer on `/`, `/demo/` and `/services-solutions/`, plus both `/trust/` forms) show a 90-day retention notice. The `/trust/` "zero data retention on disk" claim is now scoped to agent workloads, with the form exception stated.
- **Webhook authentication (`src/index.ts`)**: `POST /api/v1/webhooks/:agent_key` now requires a valid `X-PipeFish-Signature` on every request, verified before routing. Previously a request without the header skipped verification. The hard-coded fallback secret is gone, so the endpoint returns `503` until `WEBHOOK_SECRET` is set. The signature parser is now strict: a non-numeric timestamp used to slip past the 300 s replay window. Each `v1` must be 64 hex characters (case-insensitive, up to four for rotation), and comparison uses `crypto.subtle.verify`.

### Changed
- `/trust/` CISO audit package form: sends the new lead format (`name`, `email`, `company`, `plan: "custom"`, `usecase` listing the selected frameworks, package ID and seal, `source`) and gains the required Name field, with length caps that match the server. The banner shows the real `lead_id` only after the edge confirms the write, and says plainly when the request was not recorded. It no longer fabricates a `0xLEAD…` receipt, and user values are rendered with `textContent` instead of `innerHTML` (DOM XSS). Covered by `tests/trust_lead_forms.test.js`, which checks the page's payloads against the real validator and handler.
- `/trust/` mutual NDA form: it used to show "Mutual NDA generated … Check your inbox shortly" without sending anything. It now posts a `custom`-plan lead with a required Name field and confirms with the stored lead reference. On failure it says the request was not recorded and keeps the form filled in. The button reads "Request Mutual NDA" instead of promising a pre-signed NDA dispatch.
- `/trust/` forms: a lost response or a 2xx without a usable body is reported as unconfirmed, and the visitor is asked not to resubmit (avoids duplicate leads). The CISO package downloads without waiting for the lead request.
- `scripts/verify_live_edge.{js,py}` check the leads endpoint with a payload that must fail validation, so production checks no longer create leads.
- **Services & Pricing (`/services-solutions/`)**: Rebuilt around three offers, Capture (AI receptionist and missed-call text-back), Recover (Revenue Recovery Engine) and Control (Operations Approval Desk), with Control Plane Lite included in every plan.
- **Pricing reset**: Replaced the Starter/Growth/Enterprise swarm tiers, price ranges and "unlimited" scope with setup fee + capped monthly plans (Capture $499, Capture + Recover $899, Operations $1,499, Custom from $2,500), founding setup pricing for the first five deployments, a module price table and starting prices for the advanced and custom catalog.
- **Booking drawer**: Consolidated the three copies (`/`, `/services-solutions/`, `/demo/`) into `assets/pfl-booking.js`, the single source of plan prices. A failed `/api/v1/leads` request now shows an error with a contact fallback instead of a fabricated confirmation.
- **Fit call**: The free 90-minute architecture audit CTAs now offer a free 20-minute fit call; custom work starts with a $750 paid discovery, credited toward implementation.
- **Chatbot pricing replies** (`index.html`, `src/index.ts`) quote the new plans.

### Added
- `.github/workflows/node-tests.yml`: runs `npm run build` and `npm test` on Node 22 (>=22.18, per `engines`) for every pull request and push to `main`.
- `tests/test_plan_catalog.py`: keeps the static plan table and JSON-LD in sync with `assets/pfl-booking.js` and blocks retired tiers and claims.
- `tests/pfl_booking.test.js`: drawer behaviour, including the failure path.
- `tests/worker_webhook_security.test.js`: webhook authentication (missing secret, missing, wrong or expired signature, rotation), run against the real Worker.

### Removed
- `tests/test_resend_hook.py`, which asserted on hand-built dicts for the removed submitter confirmation. It is replaced by `tests/leads_intake.test.js` (handler behaviour against the real D1 schema) and `tests/test_leads_d1_migration.py` (schema, plus drift checks against the Worker and `wrangler.jsonc`).
- ASaaS savings calculator (headcount-savings estimates) and the Lemon Squeezy checkout links tied to the retired tiers.
- Aggregate outcome claims ($240K average savings, 87%/78% reductions, 4.2x, 99.99%, $1.4M+) from the homepage and benefits page, replaced with offer facts.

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
