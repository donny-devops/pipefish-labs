# server/ — PipeFish Labs Server Platform (Phase 1)

Python 3.11+ server platform: database administration across seven
backends, an MCP server, a FastAPI HTTP API, A2A agent communication,
and an API-integration framework. Read `DESIGN.md` first for the
architecture, the security invariants, and what is Phase 1 vs later.
This is a scaffold staged for review — not deployed.

## Setup

Install the optional dependency group (see
`pyproject.server-group.toml` for the snippet to merge into the root
`pyproject.toml` under `[project.optional-dependencies]`):

```bash
pip install -e ".[server]"
```

## Environment variables

Secrets are environment-only and fail closed (see `config.py`).

| Variable | Purpose |
|---|---|
| `PF_ENV` | `development` (default), `test`, or `production`. Outside dev/test, the two secrets below are required, non-placeholder, ≥32 chars. |
| `PF_API_TOKEN` | Bearer token for the HTTP API and MCP HTTP transport. |
| `PF_API_TOKEN_PREVIOUS` | Previous token, accepted during rotation. |
| `PF_A2A_SECRET` | Shared secret for A2A signing/verification and the MCP webhook-verify tool. |
| `PF_A2A_SECRET_PREVIOUS` | Previous A2A secret (rotation). |
| `PF_TENANT_ID` | Server-side tenant for this deployment (default `pipefish`). Payload tenants are ignored. |
| `PF_API_SCOPES` | JSON list of scope strings (default: db/agents/a2a read+write set). A bare string is rejected. |
| `PF_SIGNATURE_TOLERANCE_SECONDS` | Signature replay window (default 300, the Worker value). |
| `PF_RATE_LIMIT_PER_MINUTE` | Per-tenant, per-route-template budget (default 120). |
| `PF_DB_SQLITE_PATH` / `PF_DB_DUCKDB_PATH` | Register the SQLite / DuckDB backends. |
| `PF_PG_DSN` / `PF_COCKROACH_DSN` | Register PostgreSQL / CockroachDB. |
| `PF_SQLALCHEMY_URL` | Register the SQLAlchemy adapter (any URL). |
| `PF_SUPABASE_URL` + `PF_SUPABASE_SERVICE_ROLE_KEY` | Register Supabase (both or neither; key is server-side only, bypasses RLS). |
| `PF_CLICKHOUSE_URL` (+ `_DATABASE`, `_USER`, `_PASSWORD`) | Register ClickHouse (HTTP interface). |
| `RESEND_API_KEY` | Credential for the Resend connector (fail closed when unset). |

## Run each surface

```bash
# MCP over stdio (local trust)
python -m server.mcp_server

# The HTTP API (includes the agent card, DB, and A2A surfaces)
uvicorn server.api:build_default_app --factory

# MCP over streamable HTTP (bearer required)
python -c "from server.mcp_server import build_default_server, create_http_app; \
import uvicorn; uvicorn.run(create_http_app(build_default_server()), port=8765)"
```

For tests and embedding, construct directly:
`server.api.create_app(config=..., registry=...)`,
`server.mcp_server.McpServer(config=..., registry=...)`.

## Databases

Registered adapters are read-only. Queries are parameterized and pass
a read-only statement classifier; row caps and timeouts apply per
query. Migrations (ordered `.sql` files + `pf_migrations` ledger,
mirroring the D1 convention) need an explicitly writable adapter:

```python
from server.db.sqlite_adapter import SQLiteAdapter
from server.db.migrations import MigrationRunner

runner = MigrationRunner(SQLiteAdapter("app.db", read_only=False))
runner.apply("db/migrations")
```

Supabase is the exception by design: PostgREST exposes no raw SQL, so
its adapter answers metadata from the OpenAPI document and reads via
`select_table()`; `run_query` raises a capability error rather than
pretending.

## A2A

- Discovery: `GET /.well-known/agent-card.json` (30 skills).
- Create/track tasks: `POST /a2a/tasks`, `GET /a2a/tasks/{id}`,
  `POST /a2a/tasks/{id}/transition` (bearer + `Idempotency-Key` honored).
- Peer inbox: `POST /a2a/inbox` — authenticated by the A2A HMAC
  signature (timestamp window + single-use nonce), not the bearer token.
- Task storage is in-memory in Phase 1 (demo-grade; see DESIGN.md).

## Tests

```bash
python -m unittest discover -s server/tests -p "test_*.py"   # 54 tests
```
