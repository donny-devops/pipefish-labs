# 🌐 PipeFish Labs - Enterprise AI Automation & Autonomous Multi-Agent Systems

[![CI - Verify DOM](https://github.com/donny-devops/pipefish-labs/actions/workflows/verify-dom.yml/badge.svg)](https://github.com/donny-devops/pipefish-labs/actions/workflows/verify-dom.yml)
[![CodeQL](https://github.com/donny-devops/pipefish-labs/actions/workflows/codeql.yml/badge.svg)](https://github.com/donny-devops/pipefish-labs/actions/workflows/codeql.yml)
[![Secret Scanning](https://github.com/donny-devops/pipefish-labs/actions/workflows/secret-scanning.yml/badge.svg)](https://github.com/donny-devops/pipefish-labs/actions/workflows/secret-scanning.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/donny-devops/pipefish-labs/blob/main/LICENSE)
[![Website](https://img.shields.io/badge/Website-pipefishlabs.io-blue)](https://pipefishlabs.io)

PipeFish Labs is the only firm delivering AI automation, zero-trust security, autonomous multi-agent systems, and strategic management consulting as a single integrated platform — powered by **Native Mistral Handoffs** and **Managed MCP Connectors**.

---

## ⚡ Key Platform Capabilities

- **Autonomous Multi-Agent Orchestration**: Asynchronous DAG state handoffs, 8-node live execution graphs, zero wait states, and payload validation.
- **Native Mistral Handoffs**: Tool-call state persistence across agent chains with cryptographically signed JSON payloads for seamless inter-agent communication.
- **Managed MCP Connectors**: Pre-built, security-audited Model Context Protocol connectors for CRM, EMR, ERP, Phone, Email, and custom enterprise systems.
- **Code Interpreter & Document Library RAG**: On-demand code execution sandbox and retrieval-augmented generation over enterprise document libraries.
- **Agentic Zero-Trust Governance & Identity**: mTLS identity rotation, HashiCorp Vault enclaves, least-privilege tool scoping, and SOC 2-modeled control logging (self-assessed).
- **Automated Regulatory Compliance**: Embedded conformity controls aligned with EU AI Act Annex IV, CSRD sustainability reporting, and HIPAA rules.
- **High-Throughput Data & Automation**: Real-time stream telemetry, custom API middleware, and cross-stack integration across 20+ core technical disciplines.

---

## 🚀 Live Interactive Simulator

The platform includes an interactive multi-agent execution simulator. The live Worker catalog defines 26 agents, and the simulator renders 8-node execution graphs drawn from 26 scenarios:

- **Receptionist Agent**: Multi-channel voice & text intake, call routing, and CRM sync.
- **Sales Enablement Agent**: Automated lead enrichment, contract generation, and deal recovery.
- **Growth Strategy Agent**: Product analytics monitoring, dynamic A/B page variant generation, and PLG scoring.
- **Execution Agent**: High-throughput distributed API execution and parallel subagent coordination.
- **Audit Agent**: Continuous cloud log collection, access policy verification, and SOC 2 evidence packaging.
- **Analysis Agent**: Stream telemetry ingestion, retention cohort calculation, and anomaly detection.
- **Research Agent**: SEC filing synthesis, market TAM/SAM analysis, and competitive moat evaluation.
- **Self-Improving Agent**: Reflection loops, DSPy algorithmic prompt tuning, and regression eval matrices.
- **System-Optimizing Agent**: eBPF kernel profiling, EXPLAIN plan tuning, and K8s HPA autoscaling.

---

## 🐍 Python SDK

The PipeFish Labs Python SDK (`sdk/pipefish_sdk.py`) provides programmatic access to the autonomous multi-agent orchestration platform with Native Mistral Handoffs. The SDK currently runs a local simulation of the mesh: it validates the payload, builds an OpenTelemetry-style trace, and returns a modeled result without making network calls.

```python
from sdk.pipefish_sdk import PipeFishAgentMesh

# Initialize the agent mesh client
mesh = PipeFishAgentMesh(api_key="your_api_key_here")

# Trigger an 8-node execution graph with Native Mistral Handoff state persistence
result = mesh.trigger_graph_execution(
    scenario_key="systemoptimizing",
    payload={"alert": "CPU latency spike on K8s ingress pod-491"}
)

print(result)
# {
#   "scenario": "systemoptimizing",
#   "status": "COMPLETED",
#   "nodes_executed": 8,
#   "handoff_mode": "Mistral Native Handoff (Tool Call State Persistence)",
#   "mcp_connectors_verified": true,
#   ...
# }
```

---

## 🔑 Developer Portals & Key Generators

To configure PipeFish Agent Mesh connectors and execute multi-agent workflows with third-party foundation models and payment rails, provision keys from the official developer portals below:

| Provider | Portal Link | Key Prefix / Format | Notes |
|---|---|---|---|
| **Google Gemini** | [Google AI Studio API Keys](https://aistudio.google.com/app/apikey) | `AIzaSy...` | Free and pay-as-you-go tiers; multimodal vision and audio support |
| **OpenAI** | [OpenAI API Keys Dashboard](https://platform.openai.com/api-keys) | `sk-proj-...` or `sk-...` | Scoped project keys recommended for zero-data retention enclaves |
| **Anthropic (Claude)** | [Anthropic Console Keys](https://console.anthropic.com/settings/keys) | `sk-ant-api03-...` | Native MCP tool caller integration |
| **Mistral AI** | [Mistral La Plateforme Keys](https://console.mistral.ai/api-keys/) | Standard alphanumeric | Powers PipeFish Native Handoffs with zero wait states |
| **Stripe** | [Stripe Dashboard API Keys](https://dashboard.stripe.com/apikeys) | `pk_test_...` / `sk_test_...` | FinOps Agent billing and payment webhook automation |

> [!NOTE]
> All credentials used with PipeFish Labs are processed exclusively inside RAM-only confidential enclaves. Never commit active credentials to Git repositories; use our automated pre-commit hook (`python security/secret_scanner_manager.py --install-hook`).

---

## 🛠️ Repository Architecture

| Path | Description |
|------|-------------|
| `index.html` | Main platform landing page & 8-node live interactive execution simulator |
| `demo/index.html` | Standalone multi-agent execution simulator interface |
| `sdk/pipefish_sdk.py` | Python SDK for programmatic agent mesh orchestration |
| `services-solutions/` | Service catalog, 20+ specialized solutions, and investment tiers |
| `case-studies-results/` | Documented case studies (HonuEco, Omnium International, Lubrexx) |
| `benefits-testimonials/` | Client testimonials and competitive differentiation matrix |
| `affiliates-corporate-partnerships/` | Co-build, referral, and technology ecosystem tracks |
| `blog/` | Engineering deep-dive articles |
| `assets/pfl.css` | Shared site-wide design system stylesheet |
| `.github/workflows/` | CI/CD pipeline definitions |

---

## 🔒 Security

PipeFish Labs takes security seriously. Our security posture includes:

- **Vulnerability Reporting**: See [SECURITY.md](SECURITY.md) for our responsible disclosure policy. Report vulnerabilities via GitHub Private Security Advisories.
- **CodeQL Static Analysis**: Automated semantic code scanning on every push and pull request to detect vulnerabilities before they reach production.
- **Gitleaks Secret Scanning**: Continuous scanning for hardcoded secrets, API keys, and credentials across all commits and pull requests.
- **SLSA Provenance**: Supply-chain integrity verification via [SLSA Level 3](https://slsa.dev) build provenance generated by the OpenSSF SLSA Generic Generator.
- **Zero-Trust Architecture**: mTLS identity, automated secret rotation via HashiCorp Vault, eBPF Falco threat IDS, and zero-data-retention AI enclaves.
- **Post-Quantum Cryptography**: Post-Quantum Cryptography (migration rehearsal): ML-KEM-768 key encapsulation is simulated in security/pqc_mtls_manager.py (random secrets with HMAC-SHA256 tickets and 300-second rotation). No production ML-KEM or SLH-DSA (FIPS 205) implementation is deployed.

---

## 🌍 Website Hosting & Deployment

The public site at [pipefishlabs.io](https://pipefishlabs.io) is served directly
from Cloudflare's edge as [Workers static assets](https://developers.cloudflare.com/workers/static-assets/).
There is no separate origin server, so there is no origin that can go down.

### How it works

| Piece | Role |
| --- | --- |
| `scripts/build_site.py` | Copies the publishable site into `dist/` using a strict allowlist |
| `wrangler.jsonc` | Points Cloudflare at `dist/`, sets routing and the custom domains |
| `src/index.ts` | Serves `/health`, answers CORS preflight, defers everything else to the asset layer |
| `src/leads.ts` | `POST /api/v1/leads`: validates, rate-limits and stores booking-drawer leads in D1 |
| `db/d1/migrations/` | D1 (SQLite) schema for the lead store |
| `_headers` / `_redirects` | Security headers, caching, and path redirects, applied at the edge |
| `.github/workflows/deploy.yml` | Builds and deploys on every push to `main` |

The build script publishes only web file types. Python, Terraform, Rego, SQL,
Helm charts, Postman collections, and tests can never be uploaded by accident,
and the deploy workflow re-checks `dist/` before it ships.

### Local preview

```bash
make serve
```

This builds `dist/` and serves it on `http://127.0.0.1:8787` with Python's
stdlib HTTP server. Use that when you only need the static pages (including
Cloud Agent VMs).

```bash
make preview
```

This also builds `dist/`, then runs `npx wrangler dev` so you get the real
edge routing, headers, and redirects. Wrangler is fetched on first use; a
global npm install is not required.

### Deploying

Cloudflare **Workers Builds** is connected to this repository and deploys on
every push to `main`. It runs the build command declared in `wrangler.jsonc`,
so no build step needs configuring in the dashboard and no build secrets are
needed. The Worker needs four runtime secrets — `WEBHOOK_SECRET`,
`TWILIO_AUTH_TOKEN`, `VAPI_WEBHOOK_SECRET` and `RESEND_INBOUND_WEBHOOK_SECRET` — plus the optional
`RESEND_API_KEY`; see [Runtime secrets](#runtime-secrets).

To deploy by hand instead:

```bash
make deploy
```

`.github/workflows/deploy.yml` always verifies the build and re-scans the output
for source files. It deploys as well, but only if `CLOUDFLARE_API_TOKEN` is set
as a repository secret, so it cannot deploy over Workers Builds by accident.
Set both secrets below only if you want GitHub Actions to own the deploy:

| Secret | Value |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | Token using the **Edit Cloudflare Workers** template, scoped to the `pipefishlabs.io` zone |
| `CLOUDFLARE_ACCOUNT_ID` | Account ID from the Cloudflare dashboard sidebar |

### Runtime secrets

`POST /api/v1/webhooks/:agent_key` only accepts HMAC-signed requests, and it
fails closed:

| Condition | Response |
| --- | --- |
| `WEBHOOK_SECRET` is unset or blank | `503 {"error": "Webhook receiver unavailable"}`, plus a `webhook.secret_unconfigured` warning in the Worker logs |
| No `X-PipeFish-Signature` (or `X-Signature`) header | `401 {"error": "Unauthorized webhook payload"}` |
| Wrong secret, altered body, malformed header, or timestamp more than 300 s off | `401 {"error": "Unauthorized webhook payload"}` |
| Valid signature | `202`, and the payload is dispatched to the agent |

There is no default secret. Set it as an encrypted Worker secret, never in
`wrangler.jsonc` `vars`. Generate a value and keep it in your password manager,
because webhook senders need the same value:

```bash
openssl rand -hex 32
```

Then store it on the Worker. Wrangler prompts for the value:

```bash
npx wrangler secret put WEBHOOK_SECRET
```

To rotate without downtime, set `WEBHOOK_SECRET` to `new_secret,old_secret`,
move every sender to the new secret, then set it to `new_secret` alone.

Senders sign `<unix_seconds>.<raw_body>` with HMAC-SHA256 and send
`X-PipeFish-Signature: t=<unix_seconds>,v1=<hex_digest>`. `t` must appear once
as plain digits and each `v1` must be 64 hex characters; a sender may include
up to four `v1=` values while rotating.

`wrangler secret put` stores the value on the Worker only, so a shell that signs
requests needs its own copy. Read it without echoing or writing it to shell
history, and check it is set before signing:

```bash
read -rsp 'WEBHOOK_SECRET: ' WEBHOOK_SECRET && echo && export WEBHOOK_SECRET
```

The digest is computed by a process that reads the key from its environment,
so the key never appears in a command line (`openssl dgst -hmac "$KEY"` would
expose it to other local users through the process list):

```bash
: "${WEBHOOK_SECRET:?export WEBHOOK_SECRET first}"
body='{"event":"ping"}'; ts=$(date +%s)
sig=$(printf '%s.%s' "$ts" "$body" | python3 -c 'import hashlib, hmac, os, sys; print(hmac.new(os.environ["WEBHOOK_SECRET"].encode(), sys.stdin.buffer.read(), hashlib.sha256).hexdigest())')
curl -X POST https://pipefishlabs.io/api/v1/webhooks/receptionist \
  -H 'Content-Type: application/json' \
  -H "X-PipeFish-Signature: t=${ts},v1=${sig}" \
  --data-raw "$body"
```

From Python, `WebhookVerifier(secret).compute_signature(body_bytes, int(time.time()))`
in `sdk/webhook_verifier.py` produces the same header.

#### Voice webhooks

The carrier webhooks verify the provider's own authentication and fail closed
the same way: `503` while their secret is unset, `401` unless it verifies.

| Route | Worker secret | What is checked |
| --- | --- | --- |
| `POST /api/v1/webhooks/voice/twilio` | `TWILIO_AUTH_TOKEN` | `X-Twilio-Signature`: HMAC-SHA1 of the full webhook URL plus the sorted form parameters, keyed with the auth token. JSON bodies must carry a signed `bodySHA256` query parameter that matches the body. A verified callback also needs exactly one known `CallStatus` and one `CallSid`, or it gets `400`. |
| `POST /api/v1/webhooks/voice/vapi` | `VAPI_WEBHOOK_SECRET` | The server URL secret, sent by Vapi as `X-Vapi-Secret` (or `Authorization: Bearer <secret>`), compared in constant time. `X-Vapi-Secret` wins when both are sent. |

```bash
npx wrangler secret put TWILIO_AUTH_TOKEN
```

```bash
npx wrangler secret put VAPI_WEBHOOK_SECRET
```

`TWILIO_AUTH_TOKEN` is the auth token of the Twilio account that owns the
numbers pointing at this Worker. Twilio signs the exact URL configured on the
number, so configure `https://pipefishlabs.io/api/v1/webhooks/voice/twilio`
there. To rotate, promote Twilio's secondary token with
`TWILIO_AUTH_TOKEN=primary,secondary` set, then drop the old one.
`VAPI_WEBHOOK_SECRET` must equal the secret configured on the Vapi assistant's
server URL; it also accepts `new,old` during rotation.

`npm run verify:edge` (and `scripts/verify_live_edge.py`) signs its voice
requests when `TWILIO_AUTH_TOKEN` and `VAPI_WEBHOOK_SECRET` are exported in
your shell, and its mailhook request when `RESEND_INBOUND_WEBHOOK_SECRET` is.
Without them it checks that the live routes reject unsigned calls.

#### Inbound mailhook

`POST /api/v1/mailhooks/inbound` accepts Resend `email.received` webhooks only.
Resend signs every delivery with Svix, and the route fails closed the same way
as the webhooks above:

| Condition | Response |
| --- | --- |
| `RESEND_INBOUND_WEBHOOK_SECRET` is unset, blank or not a `whsec_` value | `503 {"error": "Webhook receiver unavailable"}`, plus `webhook.secret_unconfigured` (and `webhook.secret_malformed` for a value that is not base64) in the Worker logs |
| No `svix-id`, `svix-timestamp` or `svix-signature` header | `401 {"error": "Unauthorized webhook payload"}` |
| Wrong secret, altered body, id or timestamp, or timestamp more than 300 s off | `401 {"error": "Unauthorized webhook payload"}` |
| Valid signature, `email.received` event | `200 {"status": "ROUTED", ...}`, routed to an agent by subject |
| Valid signature, any other Resend event type | `200 {"status": "IGNORED"}`, so Resend does not retry it |
| Valid signature, body that is not a Resend event | `400 {"error": "Invalid mailhook payload"}` |

The signature is the base64 HMAC-SHA256 of `<svix-id>.<svix-timestamp>.<raw body>`,
keyed with the base64-decoded part of the `whsec_` secret, and is compared in
constant time. The unbranded Standard Webhooks names (`webhook-id`,
`webhook-timestamp`, `webhook-signature`) are accepted too.

1. In the Resend dashboard, add a webhook for
   `https://pipefishlabs.io/api/v1/mailhooks/inbound` with the `email.received`
   event.
2. Copy the webhook's signing secret (it starts with `whsec_`) and store it on
   the Worker. Wrangler prompts for the value:

   ```bash
   npx wrangler secret put RESEND_INBOUND_WEBHOOK_SECRET
   ```

Set the secret before the Worker version with this check is deployed: until it
is set the route answers `503`, and Resend retries the deliveries it could not
hand over. When you rotate the signing secret in Resend, set
`RESEND_INBOUND_WEBHOOK_SECRET=new_secret,old_secret`, then drop the old value
once no deliveries signed with it remain, retries included.

Resend webhooks carry the envelope and subject but not the message body, so
routing keys on the subject. The LIV envelope's `source.provider_email_id` is
the Resend `email_id`, which fetches the body from Resend's Received Emails API.
The 300 s timestamp window bounds replays; `svix-id` is not deduplicated yet.

`RESEND_API_KEY` is a different credential: the optional Resend API key that
sends the plain-text team notification for `POST /api/v1/leads` (see
[Lead intake](#lead-intake-post-apiv1leads)). While it is unset there is no
notification, and leads are still stored in D1.

### Lead intake (`POST /api/v1/leads`)

The booking drawer and the two `/trust/` forms (CISO audit package and mutual
NDA, both filed as plan `custom` with the request details in `usecase`) post
here. The Worker checks the origin, rate-limits per IP and per address
(Cloudflare Rate Limiting bindings), validates every field against fixed length
caps and the plan allowlist (`capture`, `capture-recover`, `operations`,
`custom`), and writes the lead to the `LEADS_DB` D1 database. It answers
`200 {"status":"success","lead_id":"pfl_lead_…"}` only after that write
succeeds; anything else is a non-2xx JSON error, which the drawer answers with
its email fallback and the `/trust/` forms with a "not recorded" message. The
submitter is never emailed. When `RESEND_API_KEY` is set, the team inbox in
`LEADS_NOTIFY_TO` gets a plain-text notification, which also serves as the
fallback record if D1 is unavailable.

`wrangler deploy` creates the `pipefish-leads` database on first deploy. Until
its schema is applied the endpoint returns `503`, so apply it once after that
deploy, and again whenever a migration is added:

```bash
npx wrangler d1 migrations apply pipefish-leads --remote
```

**Retention.** Lead rows are the one documented exception to the zero-data-retention
policy (see `.github/copilot-instructions.md`). Every form that posts here tells the
visitor their details are kept for up to 90 days. The Worker's scheduled handler
(`triggers.crons`) runs `purgeExpiredLeads`, which deletes rows older than
`LEADS_RETENTION_DAYS` (a `wrangler.jsonc` var: default 90, range 1–365). That uses
`idx_leads_created_at` from migration `0002`, which the command above applies. If you
change the period, update the form notices too; `tests/test_leads_d1_migration.py`
checks that they match.

Optional team notification (a Worker secret, never committed):

```bash
npx wrangler secret put RESEND_API_KEY
```

Newest untriaged leads:

```bash
npx wrangler d1 execute pipefish-leads --remote --command "SELECT id, created_at, plan, company, email FROM leads WHERE status = 'new' ORDER BY created_at DESC LIMIT 50"
```

If the deploy token cannot manage D1, create the database once with
`npx wrangler d1 create pipefish-leads` and add the returned `database_id` to
the `LEADS_DB` binding in `wrangler.jsonc`.

| Status | `error` | Meaning |
| --- | --- | --- |
| 200 | — | Stored (or forwarded to the team inbox); body carries `lead_id` |
| 400 | `validation_failed`, `invalid_json`, `invalid_payload` | Bad input; `fields` maps each bad field to a reason |
| 403 | `origin_not_allowed` | Browser request from another site |
| 413 | `payload_too_large` | Body over 16 KiB |
| 415 | `unsupported_media_type` | Not `application/json` |
| 429 | `rate_limited` | Per-IP (5/min) or per-address (3/min) limit; see `Retry-After` |
| 503 | `lead_intake_unavailable` | Neither D1 nor the team notification accepted the lead |

### Notes on domains

`wrangler.jsonc` claims `pipefishlabs.io` and `www.pipefishlabs.io` as custom
domains, which also provisions the DNS records.

The account has two Workers with identical code, `pipefish-labs` and
`pipefishlabs`, and both are connected to this repository. Workers Builds
requires the dashboard Worker name to match `name` in `wrangler.jsonc`, so every
build for `pipefishlabs` fails on that mismatch. Delete that duplicate Worker,
or disconnect it from the repository, and re-run the deploy. If the deploy then
reports that a hostname is still attached elsewhere, detach it from the stale
Worker first.

A host-level `www` to apex 301 cannot be expressed in `_redirects`, which only
accepts relative paths. Until a zone Redirect Rule is added in the dashboard,
`www` serves the same content and every page carries a `rel=canonical` pointing
at the apex domain.

## ⚙️ CI/CD Pipeline

This repository is protected by eighteen GitHub Actions workflows, including:

| Workflow | File | Purpose |
|----------|------|---------|
| **Verify DOM** | `verify-dom.yml` | DOM integrity validation for the platform landing page and simulator |
| **CodeQL** | `codeql.yml` | Semantic static analysis and vulnerability scanning |
| **Secret Scanning** | `secret-scanning.yml` | Gitleaks-based detection of hardcoded secrets and credentials |
| **SLSA Provenance** | `generator-generic-ossf-slsa3-publish.yml` | OpenSSF SLSA Level 3 supply-chain provenance generation |

---

## 📝 Engineering Blog

Deep-dive technical articles on enterprise AI architecture, security, and compliance:

- [Architecting Autonomous Multi-Agent Systems](https://pipefishlabs.io/blog/architecting-autonomous-multi-agent-systems/)
- [eBPF Falco Runtime Threat Detection for AI Workloads](https://pipefishlabs.io/blog/ebpf-falco-runtime-threat-detection-ai-workloads/)
- [EU AI Act Annex IV Conformity Guide](https://pipefishlabs.io/blog/eu-ai-act-annex-iv-conformity-guide/)
- [Model Context Protocol (MCP) Server Security](https://pipefishlabs.io/blog/model-context-protocol-mcp-server-security/)
- [Post-Quantum Cryptography Production Guide](https://pipefishlabs.io/blog/post-quantum-cryptography-production-guide/)
- [Zero-Data-Retention AI Enclaves for Enterprise Privacy](https://pipefishlabs.io/blog/zero-data-retention-ai-enclaves-enterprise-privacy/)
- [DAG State Handoff in Multi-Agent Execution](https://pipefishlabs.io/blog/dag-state-handoff-multi-agent-execution/)
- [Zero-Downtime SOC 2 Compliance Modernization](https://pipefishlabs.io/blog/zero-downtime-soc2-compliance-modernization/)

---

## 🤝 Contributing

Contributions are welcome! To get started:

1. **Fork** the repository and create a feature branch from `main`.
2. **Follow** the existing code style and project conventions.
3. **Write** clear commit messages describing your changes.
4. **Test** your changes locally before submitting a pull request.
5. **Submit** a pull request with a description of what your change does and why.

Please review our [Code of Conduct](CODE_OF_CONDUCT.md) before contributing. For security-related issues, follow the process outlined in [SECURITY.md](SECURITY.md) — do not open public issues for vulnerabilities.

---

## 📬 Connect & Inquiries

- **Website**: [pipefishlabs.io](https://pipefishlabs.io)
- **Book a Strategy Session**: [pipefishlabs.io/book-a-demo-contact/](https://pipefishlabs.io/book-a-demo-contact/)
- **Case Studies**: [pipefishlabs.io/case-studies-results/](https://pipefishlabs.io/case-studies-results/)
- **Email**: pipefish.labs@gmail.com
