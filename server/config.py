"""Environment-only configuration with fail-closed validation.

Rules (mirroring the edge Worker's secret handling in ``src/index.ts`` and
the Lemon Squeezy fail-closed fix in ``sdk/lemon_squeezy.py``):

- Secrets come from environment variables only. Nothing is read from files
  or code defaults.
- Outside development/test, a missing, placeholder, or too-short secret is
  a startup error, never a silent fallback.
- Scopes must be a JSON list of strings. A bare string is rejected rather
  than iterated character by character.
- The tenant is derived server-side from configuration. Any tenant named
  in a request payload is ignored by the API layer.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Mapping

from .errors import ConfigError

PLACEHOLDER_SECRETS = {
    "",
    "changeme",
    "change-me",
    "demo",
    "demo_webhook_secret",
    "demo_webhook_signing_secret",
    "placeholder",
    "secret",
    "test",
    "todo",
}
MIN_SECRET_LENGTH = 16
MIN_SECRET_LENGTH_PRODUCTION = 32
DEV_ENVIRONMENTS = {"development", "dev", "test", "local"}


def _require_secret(
    environ: Mapping[str, str], name: str, *, environment: str, required: bool
) -> str | None:
    value = environ.get(name)
    if value is None or value.strip() == "":
        if required:
            raise ConfigError(f"{name} is required but not set")
        return None
    value = value.strip()
    relaxed = environment in DEV_ENVIRONMENTS
    minimum = MIN_SECRET_LENGTH if relaxed else MIN_SECRET_LENGTH_PRODUCTION
    if value.lower() in PLACEHOLDER_SECRETS:
        raise ConfigError(f"{name} is set to a placeholder value; refusing to start")
    if len(value) < minimum:
        raise ConfigError(
            f"{name} is too short ({len(value)} chars); minimum is {minimum} "
            f"in the {environment!r} environment"
        )
    return value


def _parse_scopes(environ: Mapping[str, str]) -> list[str]:
    raw = environ.get("PF_API_SCOPES")
    if raw is None or raw.strip() == "":
        return ["db:read", "agents:read", "a2a:read", "a2a:write"]
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"PF_API_SCOPES is not valid JSON: {exc}") from exc
    if isinstance(parsed, str) or not isinstance(parsed, list):
        raise ConfigError("PF_API_SCOPES must be a JSON list of strings")
    if not all(isinstance(item, str) and item for item in parsed):
        raise ConfigError("PF_API_SCOPES must be a JSON list of non-empty strings")
    return list(parsed)


@dataclass(frozen=True)
class ServerConfig:
    """Validated configuration for every server surface."""

    environment: str = "development"
    tenant_id: str = "pipefish"
    api_token: str | None = None
    api_token_previous: str | None = None
    a2a_secret: str | None = None
    a2a_secret_previous: str | None = None
    scopes: list[str] = field(default_factory=list)
    signature_tolerance_seconds: int = 300
    rate_limit_per_minute: int = 120

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "ServerConfig":
        env = dict(os.environ if environ is None else environ)
        environment = env.get("PF_ENV", "development").strip().lower()
        production = environment not in DEV_ENVIRONMENTS
        api_token = _require_secret(
            env, "PF_API_TOKEN", environment=environment, required=production
        )
        a2a_secret = _require_secret(
            env, "PF_A2A_SECRET", environment=environment, required=production
        )
        previous_api = env.get("PF_API_TOKEN_PREVIOUS") or None
        previous_a2a = env.get("PF_A2A_SECRET_PREVIOUS") or None
        try:
            tolerance = int(env.get("PF_SIGNATURE_TOLERANCE_SECONDS", "300"))
        except ValueError as exc:
            raise ConfigError("PF_SIGNATURE_TOLERANCE_SECONDS must be an integer") from exc
        if tolerance <= 0 or tolerance > 3600:
            raise ConfigError("PF_SIGNATURE_TOLERANCE_SECONDS must be between 1 and 3600")
        try:
            rate = int(env.get("PF_RATE_LIMIT_PER_MINUTE", "120"))
        except ValueError as exc:
            raise ConfigError("PF_RATE_LIMIT_PER_MINUTE must be an integer") from exc
        if rate <= 0:
            raise ConfigError("PF_RATE_LIMIT_PER_MINUTE must be positive")
        return cls(
            environment=environment,
            tenant_id=env.get("PF_TENANT_ID", "pipefish").strip() or "pipefish",
            api_token=api_token,
            api_token_previous=previous_api,
            a2a_secret=a2a_secret,
            a2a_secret_previous=previous_a2a,
            scopes=_parse_scopes(env),
            signature_tolerance_seconds=tolerance,
            rate_limit_per_minute=rate,
        )

    @property
    def api_tokens(self) -> list[str]:
        """Current + previous bearer tokens (rotation window)."""
        return [t for t in (self.api_token, self.api_token_previous) if t]

    @property
    def a2a_secrets(self) -> list[str]:
        """Current + previous A2A signing secrets (rotation window)."""
        return [s for s in (self.a2a_secret, self.a2a_secret_previous) if s]
