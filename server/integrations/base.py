"""Base connector: auth, retry/backoff, idempotency, structured errors."""

from __future__ import annotations

import os
import time
import uuid
from typing import Any, Mapping

from ..errors import ConfigError, PlatformError

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class ConnectorError(PlatformError):
    """An upstream API failure, mapped to a stable shape."""

    def __init__(self, message: str, *, status_code: int | None = None,
                 upstream_code: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code or 502
        self.code = "upstream_error"
        self.upstream_code = upstream_code


class BaseConnector:
    """Shared HTTP behavior for outbound API integrations.

    - Auth comes from an environment variable, never from code. A
      missing credential is a ConfigError at construction (fail closed).
    - Retries: 429/5xx only, exponential backoff, honoring Retry-After.
      The sleeper is injectable so tests do not actually wait.
    - Mutating calls (POST/PUT/PATCH/DELETE) carry an Idempotency-Key
      header; callers may supply their own key to make retries safe.
    - Errors surface as ConnectorError with the upstream status/code -
      response bodies are never echoed into exception messages wholesale.
    """

    name = "base"

    def __init__(self, *, base_url: str, auth_env: str | None = None,
                 auth_scheme: str = "bearer", client: Any = None,
                 max_retries: int = 3, backoff_base: float = 0.5,
                 sleeper: Any = time.sleep, timeout: float = 30.0) -> None:
        if not base_url:
            raise ConfigError(f"{self.name}: base_url is required")
        self.base_url = base_url.rstrip("/")
        self._credential: str | None = None
        self._auth_scheme = auth_scheme
        if auth_env is not None:
            credential = os.environ.get(auth_env)
            if not credential:
                raise ConfigError(
                    f"{self.name}: credential env var {auth_env} is not set (fail closed)"
                )
            self._credential = credential
        self._client = client
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._sleeper = sleeper
        self._timeout = timeout

    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(base_url=self.base_url, timeout=self._timeout)
        return self._client

    def _headers(self, *, mutating: bool, idempotency_key: str | None) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._credential:
            if self._auth_scheme == "bearer":
                headers["Authorization"] = f"Bearer {self._credential}"
            elif self._auth_scheme == "api-key":
                headers["X-API-Key"] = self._credential
        if mutating:
            headers["Idempotency-Key"] = idempotency_key or uuid.uuid4().hex
        return headers

    def request(self, method: str, path: str, *, json_body: Any = None,
                params: Mapping[str, str] | None = None,
                idempotency_key: str | None = None) -> Any:
        mutating = method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
        headers = self._headers(mutating=mutating, idempotency_key=idempotency_key)
        attempt = 0
        while True:
            try:
                response = self._http().request(
                    method, path, json=json_body, params=params, headers=headers
                )
            except Exception as exc:
                if attempt >= self._max_retries:
                    raise ConnectorError(f"{self.name}: transport failure: {exc}",
                                         status_code=502) from exc
                self._sleep(attempt, None)
                attempt += 1
                continue
            if response.status_code < 400:
                return response.json() if response.content else {}
            if response.status_code in RETRYABLE_STATUS and attempt < self._max_retries:
                self._sleep(attempt, response.headers.get("Retry-After"))
                attempt += 1
                continue
            raise self._map_error(response)

    def _sleep(self, attempt: int, retry_after: str | None) -> None:
        delay = self._backoff_base * (2 ** attempt)
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                # Intentional swallow: Retry-After is advisory and may
                # legally be an HTTP-date instead of a number of seconds.
                # An unparseable value just means "keep the computed
                # exponential backoff" - it is never worth failing or
                # delaying a retry over a malformed hint.
                pass
        self._sleeper(delay)

    def _map_error(self, response: Any) -> ConnectorError:
        upstream_code = None
        try:
            payload = response.json()
            if isinstance(payload, dict):
                upstream_code = payload.get("name") or payload.get("code") or payload.get("error")
        except Exception:
            upstream_code = None
        return ConnectorError(
            f"{self.name}: upstream returned HTTP {response.status_code}",
            status_code=response.status_code, upstream_code=upstream_code,
        )

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)
