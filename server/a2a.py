"""Agent-to-Agent (A2A) communication.

Pieces:
- ``AgentCard``: the discovery document served at
  ``/.well-known/agent-card.json``.
- Task lifecycle: submitted -> working -> completed | failed, enforced
  by ``Task.transition``.
- ``TaskStore``: the persistence interface. ``InMemoryTaskStore`` is the
  Phase 1 implementation and is DEMO-GRADE: single process, lost on
  restart. (Lesson carried from the decision-engine project: in-memory
  billing/usage state was a production NO-GO there; the same applies to
  task state here. Phase 2 drops a durable backend behind this
  interface without changing callers.)
- Signed dispatch/inbox: HMAC-SHA256 over the payload with a shared
  secret from the environment, timestamp + single-use nonce for replay
  resistance - see ``security.sign_a2a`` / ``security.verify_a2a``,
  which extend the edge Worker's webhook verification conventions.

Tenant rule: a task belongs to the tenant that created it. Reads by a
different tenant return not-found, never forbidden, so existence does
not leak across tenants.
"""

from __future__ import annotations

import json
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import ConflictError, NotFoundError
from .security import ReplayStore, VerifyResult, sign_a2a, verify_a2a

TASK_STATES = ("submitted", "working", "completed", "failed")
_TRANSITIONS: dict[str, set[str]] = {
    "submitted": {"working", "failed"},
    "working": {"completed", "failed"},
    "completed": set(),
    "failed": set(),
}


@dataclass
class Task:
    id: str
    tenant_id: str
    agent_key: str
    payload: dict[str, Any]
    state: str = "submitted"
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    history: list[dict[str, Any]] = field(default_factory=list)

    def transition(self, new_state: str, *, result: dict[str, Any] | None = None,
                   error: str | None = None) -> None:
        if new_state not in TASK_STATES:
            raise ConflictError(f"unknown task state: {new_state}")
        if new_state not in _TRANSITIONS[self.state]:
            raise ConflictError(f"illegal task transition: {self.state} -> {new_state}")
        self.state = new_state
        if result is not None:
            self.result = result
        if error is not None:
            self.error = error
        self.updated_at = time.time()
        self.history.append({"state": new_state, "at": self.updated_at})

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "tenant_id": self.tenant_id, "agent_key": self.agent_key,
            "payload": self.payload, "state": self.state, "result": self.result,
            "error": self.error, "created_at": self.created_at,
            "updated_at": self.updated_at, "history": self.history,
        }


class TaskStore(ABC):
    """Persistence contract for tasks. Implementations must scope every
    read by tenant and raise NotFoundError for cross-tenant ids."""

    @abstractmethod
    def create(self, task: Task) -> Task:
        raise NotImplementedError

    @abstractmethod
    def get(self, tenant_id: str, task_id: str) -> Task:
        raise NotImplementedError

    @abstractmethod
    def list(self, tenant_id: str) -> list[Task]:
        raise NotImplementedError

    @abstractmethod
    def save(self, task: Task) -> None:
        raise NotImplementedError


class InMemoryTaskStore(TaskStore):
    """DEMO-GRADE store: in-memory, single process, lost on restart."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}

    def create(self, task: Task) -> Task:
        self._tasks[task.id] = task
        return task

    def get(self, tenant_id: str, task_id: str) -> Task:
        task = self._tasks.get(task_id)
        if task is None or task.tenant_id != tenant_id:
            raise NotFoundError(f"task not found: {task_id}")
        return task

    def list(self, tenant_id: str) -> list[Task]:
        return [t for t in self._tasks.values() if t.tenant_id == tenant_id]

    def save(self, task: Task) -> None:
        self._tasks[task.id] = task


def new_task(tenant_id: str, agent_key: str, payload: dict[str, Any]) -> Task:
    return Task(id=f"task_{uuid.uuid4().hex[:24]}", tenant_id=tenant_id,
                agent_key=agent_key, payload=payload)


@dataclass
class AgentCard:
    """Discovery document model (A2A agent card shape)."""

    name: str = "PipeFish Labs Agent Mesh"
    description: str = (
        "Productized automation mesh: 30 agents for lead capture/recovery, "
        "operations, support, billing, onboarding, and privacy enforcement."
    )
    url: str = "https://pipefishlabs.io"
    version: str = "0.1.0"
    protocol_version: str = "0.3.0"

    def to_dict(self, agents: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "url": self.url,
            "version": self.version,
            "protocolVersion": self.protocol_version,
            "capabilities": {"streaming": False, "pushNotifications": False},
            "authentication": {"schemes": ["bearer", "hmac-sha256"]},
            "defaultInputModes": ["application/json"],
            "defaultOutputModes": ["application/json"],
            "skills": [
                {
                    "id": agent["key"], "name": agent["title"],
                    "description": f"{agent['domain']} agent, mode {agent['mode']}",
                    "tags": [agent["domain"]],
                }
                for agent in agents
            ],
        }


class A2ADispatcher:
    """Signs outbound tasks and verifies inbound ones.

    The HTTP client is injectable for tests. Secrets come from config
    (environment) - constructing a dispatcher without a secret is an
    error, not a silent unsigned mode.
    """

    def __init__(self, *, secrets: list[str], client: Any = None,
                 replay_store: ReplayStore | None = None, tolerance: int = 300) -> None:
        if not secrets:
            from .errors import ConfigError

            raise ConfigError("A2A signing secret is required (PF_A2A_SECRET)")
        self._secrets = secrets
        self._client = client
        self._replay_store = replay_store or ReplayStore()
        self._tolerance = tolerance

    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=30.0)
        return self._client

    def dispatch(self, url: str, task: Task) -> dict[str, Any]:
        body = json.dumps(task.to_dict(), separators=(",", ":"), sort_keys=True).encode()
        headers = sign_a2a(self._secrets[0], body)
        headers["Content-Type"] = "application/json"
        response = self._http().post(url, content=body, headers=headers)
        response.raise_for_status()
        return response.json() if response.content else {}

    def verify_inbound(self, body: bytes, headers: Mapping[str, str]) -> VerifyResult:
        lowered = {k.lower(): v for k, v in headers.items()}
        return verify_a2a(
            self._secrets, body,
            timestamp_header=lowered.get("x-pipefish-timestamp"),
            nonce=lowered.get("x-pipefish-nonce"),
            signature_header=lowered.get("x-pipefish-signature"),
            replay_store=self._replay_store, tolerance=self._tolerance,
        )
