"""FastAPI HTTP API for the server platform.

Surface map:
- Public: ``GET /health`` and ``GET /.well-known/agent-card.json``
  (discovery documents carry no tenant data).
- Everything else requires the configured bearer token. The tenant is
  derived from server config - a tenant named in a payload is ignored,
  and cross-tenant task reads return 404, not 403.
- DB endpoints are read-only (the adapters enforce the statement
  classifier) and require the ``db:read`` scope.
- Mutating POSTs accept an ``Idempotency-Key`` header: a true replay
  returns the stored response with no second execution; the same key
  with a different payload is a 409 conflict.
- Rate limiting is keyed on (tenant, route template), so identifiers in
  the path cannot mint fresh buckets.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .a2a import A2ADispatcher, AgentCard, InMemoryTaskStore, TaskStore, new_task
from .config import ServerConfig
from .db.base import DatabaseAdapter
from .errors import NotFoundError, PlatformError
from .roster import get_agent, list_agents
from .security import IdempotencyStore, RateLimiter, SecurityServices, authenticate, payload_hash


class QueryBody(BaseModel):
    sql: str
    params: list[Any] | dict[str, Any] | None = None


class TaskBody(BaseModel):
    agent_key: str
    payload: dict[str, Any] = {}
    tenant_id: str | None = None  # accepted and IGNORED: tenant is server-derived


class TransitionBody(BaseModel):
    state: str
    result: dict[str, Any] | None = None
    error: str | None = None


def create_app(*, config: ServerConfig, registry: dict[str, DatabaseAdapter],
               task_store: TaskStore | None = None,
               security_services: SecurityServices | None = None,
               dispatcher: A2ADispatcher | None = None) -> Any:
    store = task_store or InMemoryTaskStore()
    services = security_services or SecurityServices(
        rate_limiter=RateLimiter(per_minute=config.rate_limit_per_minute)
    )
    a2a = dispatcher
    if a2a is None and config.a2a_secrets:
        a2a = A2ADispatcher(secrets=config.a2a_secrets,
                            replay_store=services.replay_store,
                            tolerance=config.signature_tolerance_seconds)

    app = FastAPI(title="PipeFish Labs Server Platform", version="0.1.0")

    def error_response(exc: PlatformError) -> Any:
        return JSONResponse({"error": exc.code, "message": exc.message},
                            status_code=exc.status_code)

    def principal(request: Request, scope: str) -> Any:
        auth = authenticate(
            request.headers.get("authorization"), tokens=config.api_tokens,
            tenant_id=config.tenant_id, scopes=config.scopes,
        )
        auth.require_scope(scope)
        route = request.scope.get("route")
        template = getattr(route, "path", request.url.path)
        if services.rate_limiter is not None:
            services.rate_limiter.check(auth.tenant_id, template)
        return auth

    def adapter_or_404(name: str) -> DatabaseAdapter:
        try:
            return registry[name]
        except KeyError:
            raise NotFoundError(f"unknown database: {name}") from None

    async def idempotent(request: Request, route: str, tenant: str,
                         handler: Any) -> Any:
        """Run ``handler`` under the Idempotency-Key contract if present."""
        key = request.headers.get("idempotency-key")
        body = await request.body()
        if not key:
            return await handler()
        store_: IdempotencyStore = services.idempotency_store
        digest = payload_hash(body)
        existing = store_.begin(tenant, route, key, digest)  # raises on conflict
        if existing is not None:
            return JSONResponse(
                content=json.loads(existing.response_body or b"{}"),
                status_code=existing.status_code,
                headers={"Idempotency-Replayed": "true"},
            )
        response = await handler()
        raw = response.body if hasattr(response, "body") else b""
        store_.complete(tenant, route, key, digest, response.status_code, raw)
        return response

    # -- public ---------------------------------------------------------------
    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": "0.1.0", "environment": config.environment}

    @app.get("/.well-known/agent-card.json")
    async def agent_card() -> dict[str, Any]:
        agents = [
            {"key": a.key, "title": a.title, "domain": a.domain, "mode": a.mode}
            for a in list_agents()
        ]
        return AgentCard(url="https://pipefishlabs.io").to_dict(agents)

    # -- authenticated ----------------------------------------------------------
    @app.get("/ready")
    async def ready(request: Request) -> Any:
        try:
            principal(request, "db:read")
            checks = {name: adapter.health() for name, adapter in registry.items()}
            ok = all(check["ok"] for check in checks.values())
            return JSONResponse(
                {"status": "ready" if ok else "degraded", "databases": checks},
                status_code=200 if ok else 503,
            )
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/agents")
    async def agents(request: Request) -> Any:
        try:
            principal(request, "agents:read")
            items = [
                {"key": a.key, "title": a.title, "domain": a.domain, "mode": a.mode}
                for a in list_agents()
            ]
            return {"total": len(items), "agents": items}
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/agents/{key}")
    async def agent_detail(key: str, request: Request) -> Any:
        try:
            principal(request, "agents:read")
            agent = get_agent(key)
            return {"key": agent.key, "title": agent.title,
                    "domain": agent.domain, "mode": agent.mode}
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/db/health")
    async def db_health(request: Request) -> Any:
        try:
            principal(request, "db:read")
            return {name: adapter.health() for name, adapter in registry.items()}
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/db/{name}/tables")
    async def db_tables(name: str, request: Request) -> Any:
        try:
            principal(request, "db:read")
            return {"database": name, "tables": adapter_or_404(name).list_tables()}
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/db/{name}/tables/{table}")
    async def db_describe(name: str, table: str, request: Request) -> Any:
        try:
            principal(request, "db:read")
            info = adapter_or_404(name).describe_table(table)
            return {"database": name, "table": info.name, "columns": info.columns}
        except PlatformError as exc:
            return error_response(exc)

    @app.post("/db/{name}/query")
    async def db_query(name: str, body: QueryBody, request: Request) -> Any:
        try:
            principal(request, "db:read")
            result = adapter_or_404(name).run_query(body.sql, body.params)
            return {
                "database": name, "columns": result.columns, "rows": result.rows,
                "row_count": result.row_count, "truncated": result.truncated,
                "duration_ms": result.duration_ms,
            }
        except PlatformError as exc:
            return error_response(exc)

    # -- A2A ---------------------------------------------------------------------
    @app.post("/a2a/tasks", status_code=201)
    async def create_task(body: TaskBody, request: Request) -> Any:
        try:
            auth = principal(request, "a2a:write")
            get_agent(body.agent_key)  # validates the agent exists

            async def handler() -> Any:
                task = new_task(auth.tenant_id, body.agent_key, body.payload)
                store.create(task)
                return JSONResponse(task.to_dict(), status_code=201)

            return await idempotent(request, "POST /a2a/tasks", auth.tenant_id, handler)
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/a2a/tasks")
    async def list_tasks(request: Request) -> Any:
        try:
            auth = principal(request, "a2a:read")
            return {"tasks": [t.to_dict() for t in store.list(auth.tenant_id)]}
        except PlatformError as exc:
            return error_response(exc)

    @app.get("/a2a/tasks/{task_id}")
    async def get_task(task_id: str, request: Request) -> Any:
        try:
            auth = principal(request, "a2a:read")
            return store.get(auth.tenant_id, task_id).to_dict()
        except PlatformError as exc:
            return error_response(exc)

    @app.post("/a2a/tasks/{task_id}/transition")
    async def transition_task(task_id: str, body: TransitionBody, request: Request) -> Any:
        try:
            auth = principal(request, "a2a:write")
            task = store.get(auth.tenant_id, task_id)
            task.transition(body.state, result=body.result, error=body.error)
            store.save(task)
            return task.to_dict()
        except PlatformError as exc:
            return error_response(exc)

    @app.post("/a2a/inbox")
    async def inbox(request: Request) -> Any:
        """Signed inbound dispatch. No bearer token: the HMAC signature,
        timestamp window, and single-use nonce are the authentication."""
        if a2a is None:
            return JSONResponse(
                {"error": "not_configured", "message": "A2A secret is not configured"},
                status_code=503,
            )
        raw = await request.body()
        result = a2a.verify_inbound(raw, dict(request.headers))
        if not result.valid:
            return JSONResponse(
                {"error": "unauthorized", "message": result.reason}, status_code=401
            )
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return JSONResponse(
                {"error": "bad_request", "message": "inbox payload must be JSON"},
                status_code=400,
            )
        agent_key = payload.get("agent_key", "")
        try:
            get_agent(agent_key)
        except PlatformError as exc:
            return error_response(exc)
        task = new_task(config.tenant_id, agent_key, payload.get("payload", {}))
        store.create(task)
        return JSONResponse({"accepted": True, "task": task.to_dict()}, status_code=202)

    return app


def build_default_app(environ: dict[str, str] | None = None) -> Any:
    from .db.registry import build_registry

    config = ServerConfig.from_env(environ)
    return create_app(config=config, registry=build_registry(environ))
