"""MCP server for the PipeFish server platform.

Relationship to ``sdk/mcp_server.py`` (the existing reference server):
- REUSED: the hand-rolled JSON-RPC 2.0 framing over stdio, the
  ``initialize`` / ``tools/list`` / ``tools/call`` method shape, the
  ``list_agents`` roster content (extended to the 30-agent catalog),
  and the ``{"content": [{"type": "text", ...}]}`` tool-result shape.
- REPLACED: the ``vault_lease_issue`` tool, whose "lease" was a local
  stub that fabricated a lease id (``auth/token/pipefish-<role>-<ttl>s``)
  without any vault. There is no replacement tool: this server does not
  issue credentials. Auth is a real check - the HTTP transport requires
  the configured bearer token (``security.authenticate``), and stdio is
  local-trust only, exactly like the reference server.
- REPLACED: simulated tool outputs (the reference server returns
  fabricated metrics for several tools). Every tool here either reads
  real local state (the DB registry, the roster) or verifies a real
  signature. Nothing fabricates a result.

Transports: stdio (JSON-RPC per line) and streamable HTTP (a small
FastAPI app serving POST /mcp with bearer auth). Tools are read-only:
DB access goes through read-only adapters, and the query tool enforces
the read-only statement classifier.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from .config import ServerConfig
from .db.base import DatabaseAdapter
from .errors import PlatformError
from .roster import get_agent, list_agents
from .security import authenticate, verify_pipefish

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "pipefish-labs-server-platform", "version": "0.1.0"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "db_health",
        "description": "Health of one configured database (or all of them).",
        "inputSchema": {
            "type": "object",
            "properties": {"database": {"type": "string"}},
        },
    },
    {
        "name": "db_list_tables",
        "description": "List tables in a configured database.",
        "inputSchema": {
            "type": "object",
            "properties": {"database": {"type": "string"}},
            "required": ["database"],
        },
    },
    {
        "name": "db_describe_table",
        "description": "Column metadata for one table.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "database": {"type": "string"},
                "table": {"type": "string"},
            },
            "required": ["database", "table"],
        },
    },
    {
        "name": "db_query",
        "description": "Run a read-only, parameterized query. Non-SELECT "
                       "statements are rejected at the adapter layer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "database": {"type": "string"},
                "sql": {"type": "string"},
                "params": {"type": "array", "items": {}},
            },
            "required": ["database", "sql"],
        },
    },
    {
        "name": "list_agents",
        "description": "List the 30 registered PipeFish agents with domain and mode.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_agent",
        "description": "Look up one agent by key.",
        "inputSchema": {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
        },
    },
    {
        "name": "verify_webhook_signature",
        "description": "Verify a PipeFish HMAC-SHA256 webhook signature "
                       "(the edge Worker's scheme).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scheme": {"type": "string", "enum": ["pipefish"]},
                "body": {"type": "string"},
                "signature_header": {"type": "string"},
                "svix_id": {"type": "string"},
                "svix_timestamp": {"type": "string"},
            },
            "required": ["body", "signature_header"],
        },
    },
]


def _text(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    return {
        "isError": is_error,
        "content": [{"type": "text", "text": json.dumps(payload, indent=2, default=str)}],
    }


class McpServer:
    """Transport-agnostic MCP tool server (JSON-RPC 2.0)."""

    def __init__(self, *, config: ServerConfig,
                 registry: dict[str, DatabaseAdapter]) -> None:
        self.config = config
        self.registry = registry

    # -- tool implementations ------------------------------------------------
    def _adapter(self, name: str) -> DatabaseAdapter:
        try:
            return self.registry[name]
        except KeyError:
            raise PlatformError(f"unknown database: {name}", code="unknown_database") from None

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(self._dispatch(name, args))
        except PlatformError as exc:
            return _text({"error": exc.code, "message": exc.message}, is_error=True)
        except Exception as exc:  # tool errors are data, not crashes
            return _text({"error": "tool_error", "message": str(exc)}, is_error=True)

    def _dispatch(self, name: str, args: dict[str, Any]) -> Any:
        if name == "db_health":
            database = args.get("database")
            if database:
                return self._adapter(database).health()
            return {key: adapter.health() for key, adapter in self.registry.items()}
        if name == "db_list_tables":
            return {"tables": self._adapter(args["database"]).list_tables()}
        if name == "db_describe_table":
            info = self._adapter(args["database"]).describe_table(args["table"])
            return {"name": info.name, "kind": info.kind, "columns": info.columns}
        if name == "db_query":
            result = self._adapter(args["database"]).run_query(
                args["sql"], args.get("params")
            )
            return {
                "columns": result.columns, "rows": result.rows,
                "row_count": result.row_count, "truncated": result.truncated,
            }
        if name == "list_agents":
            agents = [
                {"key": a.key, "title": a.title, "domain": a.domain, "mode": a.mode}
                for a in list_agents()
            ]
            return {"total_agents": len(agents), "agents": agents}
        if name == "get_agent":
            agent = get_agent(args["key"])
            return {"key": agent.key, "title": agent.title,
                    "domain": agent.domain, "mode": agent.mode}
        if name == "verify_webhook_signature":
            # Svix verification deliberately not offered here: the Resend
            # mailhook secret is a Worker secret, not a server-platform
            # secret. ``security.verify_svix`` exists for callers that hold
            # it; the edge remains the mailhook verification point.
            body = str(args["body"]).encode("utf-8")
            result = verify_pipefish(
                self.config.a2a_secrets, body, args["signature_header"],
                tolerance=self.config.signature_tolerance_seconds,
            )
            return {"valid": result.valid, "reason": result.reason, "scheme": "pipefish"}
        raise PlatformError(f"unknown tool: {name}", code="unknown_tool")

    # -- JSON-RPC --------------------------------------------------------------
    def handle_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        method = request.get("method")
        req_id = request.get("id")
        if method == "initialize":
            result: Any = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = request.get("params", {})
            result = self.call_tool(params.get("name", ""), params.get("arguments", {}))
        elif method in ("notifications/initialized", "ping"):
            if req_id is None:
                return None
            result = {} if method == "ping" else {}
        else:
            if req_id is None:
                return None
            return {
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": f"method not found: {method}"},
            }
        if req_id is None:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "result": result}


def run_stdio(server: McpServer, *, stdin: Any = None, stdout: Any = None) -> None:
    """Serve JSON-RPC per line on stdio. Local-trust transport."""
    source = stdin or sys.stdin
    sink = stdout or sys.stdout
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = server.handle_request(request)
        if response is not None:
            sink.write(json.dumps(response) + "\n")
            sink.flush()


def create_http_app(server: McpServer) -> Any:
    """Streamable-HTTP transport: POST /mcp, bearer token required."""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    app = FastAPI(title="PipeFish MCP Server", version=SERVER_INFO["version"])

    async def mcp_endpoint(request: Request) -> Any:
        try:
            authenticate(
                request.headers.get("authorization"),
                tokens=server.config.api_tokens,
                tenant_id=server.config.tenant_id,
                scopes=server.config.scopes,
            )
        except PlatformError as exc:
            return JSONResponse({"error": exc.code, "message": exc.message},
                                status_code=exc.status_code)
        payload = await request.json()
        response = server.handle_request(payload)
        if response is None:
            return JSONResponse({}, status_code=202)
        return JSONResponse(response)

    # FastAPI resolves annotations from module globals; Request was
    # imported locally (to keep stdio use dependency-free), so set the
    # resolved annotations explicitly before registering the route.
    mcp_endpoint.__annotations__ = {"request": Request, "return": Any}
    app.post("/mcp")(mcp_endpoint)
    return app


def build_default_server(environ: dict[str, str] | None = None) -> McpServer:
    from .db.registry import build_registry

    config = ServerConfig.from_env(environ)
    return McpServer(config=config, registry=build_registry(environ))


def main() -> None:  # pragma: no cover - process entry point
    run_stdio(build_default_server())


if __name__ == "__main__":  # pragma: no cover
    main()
