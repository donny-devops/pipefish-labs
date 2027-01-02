# PipeFish Labs Server Platform — Design (Phase 1)

Status: **Phase 1 scaffold, staged for review. Not deployed, not
production.** This package adds a Python server platform (`server/`)
beside the existing edge Worker. It extends what the repo already has;
it does not replace any of it.

## What already existed (audit summary)

| Existing piece | What it is | How this package relates |
|---|---|---|
| `src/index.ts` | Cloudflare Worker: HTTP API gateway, webhook router with HMAC-SHA256 + anti-replay, Svix mailhook verification, MCP SSE routes, lead intake | The signature schemes, fail-closed secret posture (503 while unset), and rotation conventions are the alignment target. This package mirrors them in Python; the Worker stays the edge. |
| `src/leads.ts` + `db/d1/migrations/` | D1 lead store, ordered `.sql` migrations with a ledger table | The migrations runner in `server/db/migrations.py` mirrors this convention (`pf_migrations` ledger, filename order, apply-once). |
| `sdk/mcp_server.py` | Reference MCP server, hand-rolled JSON-RPC over stdio; includes a `vault_lease_issue` tool whose lease is a **local stub** (fabricated lease id, no vault) | `server/mcp_server.py` reuses its JSON-RPC framing and roster tool shape, extends the roster to 30 agents, and **deletes the stub tool** — this package issues no credentials. See "Reused vs replaced" in that module's docstring. |
| `sdk/pipefish_sdk.ts` | TypeScript SDK: agent key union (26), remote MCP tool types | Roster keys/domains/modes align with it; the roster here adds the 4 agents from PR #64 (30 total). |
| `db/schema.sql` | Supabase/PostgreSQL schema with tenants, RLS-oriented design | The tenant model aligns: tenants are first-class and every task/query is tenant-scoped server-side. The schema is not modified in Phase 1. |
| PipeFish middleware (separate repo) | Stripe payments/entitlements, vendor connectors | Stripe is **referenced, not duplicated**. The integrations framework here covers Resend + generic REST; Stripe stays where it lives. |

## Component map (new)

```
server/
  config.py          env-only config, fail-closed validation
  security.py        PipeFish/Svix HMAC verify, A2A signing + nonce replay
                     store, bearer auth, idempotency store, rate limiter
  roster.py          the 30-agent catalog (public data only)
  db/                adapter interface + 7 backends + migrations + registry
  mcp_server.py      MCP over stdio + streamable HTTP (bearer required)
  api.py             FastAPI HTTP API (health, ready, agents, DB, A2A)
  a2a.py             agent card, task lifecycle, TaskStore interface,
                     signed dispatcher / inbox verification
  integrations/      BaseConnector (retry/idempotency/errors), Resend,
                     generic REST
  tests/             54 tests (see REPORT.md for what is live-verified)
```

## Security invariants

1. **Auth on every surface.** Only `GET /health` and the agent card are
   public (they carry no tenant data). MCP HTTP, every API route beyond
   those two, and all DB endpoints require the configured bearer token.
   MCP stdio is local-trust, as with the reference server.
2. **Fail closed on secrets.** Secrets come from the environment only.
   Missing, placeholder, or (in production) short secrets refuse
   startup — the same posture as the Worker's webhook receivers (503
   while unset) and the Lemon Squeezy fix (no demo-secret fallback).
3. **Tenant scoping from the credential side.** The tenant is derived
   from server config bound to the token. A tenant named in a payload
   is ignored (tested). Cross-tenant task reads return **404, not
   403**, so existence does not leak.
4. **Read-only by default for data.** DB adapters are read-only unless
   explicitly constructed otherwise; the query path runs a statement
   classifier that rejects writes, multi-statements, data-modifying
   CTEs, and `SELECT ... INTO` before anything reaches a server.
   Admin/migration work requires a non-read-only adapter — a visible,
   deliberate act.
5. **Parameterized only.** There is no API that interpolates values
   into SQL: qmark/format drivers bind natively, SQLAlchemy uses named
   binds, ClickHouse binds via `param_<name>`, Supabase reads go
   through PostgREST parameters.
6. **Idempotency on mutating calls.** `Idempotency-Key` on API POSTs
   and connector calls: true replays return the stored response with
   no second execution; the same key with a different payload is a
   409 conflict (tested both ways).
7. **Replay resistance.** PipeFish/A2A signatures carry a timestamp in
   a ±300 s window (the Worker's tolerance). A2A adds a single-use
   nonce, consumed on first successful verification (tested).
8. **Rate-limit hooks.** The API limiter keys buckets on
   (tenant, route template) — never the raw path — so varying an id in
   the URL cannot mint fresh buckets (tested).
9. **Secrets stay out of payloads and logs.** Task documents, the
   agent card, and tool results contain no credential material; auth
   travels in headers only.
10. **Honest state.** In-memory stores (tasks, idempotency, replay,
    rate limits) are labeled demo-grade in code and here: single
    process, lost on restart. The decision-engine lesson — in-memory
    billing/usage state was a production NO-GO — applies verbatim to
    task state; Phase 2 puts durable backends behind the same
    interfaces.

## Cross-runtime signing contract

The PipeFish scheme is implemented twice (Worker TypeScript, this
package's Python) and must not drift:

- Header: `X-PipeFish-Signature: t=<unix_seconds>,v1=<hex HMAC-SHA256>`
- Signed content: `"<timestamp>." || raw body bytes`
- Window: ±300 s; up to 4 `v1` candidates; rotation secrets are a list,
  first match wins; comparison is constant-time.
- A2A extension: signed content is `"<timestamp>.<nonce>." || body`
  with headers `X-PipeFish-Timestamp`, `X-PipeFish-Nonce`,
  `X-PipeFish-Signature`. Test vectors for both schemes, including a
  Unicode body, live in `tests/test_security_config.py`.

## Phase plan

**Phase 1 (this package):** the DB layer (SQLite/DuckDB live-verified;
PostgreSQL/CockroachDB/Supabase/ClickHouse/SQLAlchemy contract-tested
with mocks, SQLAlchemy also live on SQLite), MCP server (stdio + HTTP),
HTTP API, A2A lifecycle + signed dispatch with in-memory stores,
integrations framework + Resend/generic connectors, config/security
primitives, tests.

**Phase 2:** durable TaskStore/idempotency/replay/rate-limit backends
(PostgreSQL or D1, behind the existing interfaces); signed bearer
tokens with `exp`/`sub`/`jti` claims and per-token scopes (Phase 1 uses
one opaque token + config scopes — expiry is the named gap); live
verification of the four mocked backends against real servers;
migration coverage for SQLAlchemy/ClickHouse placeholder styles;
streaming MCP transport hardening and per-tool scopes.

**Phase 3:** deployment packaging (container + Worker interop tests
against the signing contract), observability (structured audit log of
auth/idempotency/replay events), key rotation automation.
