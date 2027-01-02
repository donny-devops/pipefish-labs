"""Signing, verification, replay, idempotency, and rate-limit primitives.

Alignment with the edge Worker (``src/index.ts``) is deliberate:

- PipeFish webhook signatures use the Worker's exact scheme:
  header ``X-PipeFish-Signature: t=<unix_seconds>,v1=<hex HMAC-SHA256>``,
  signed content ``"<timestamp>." || raw body bytes``, a +/-300 s replay
  window, up to 4 signature candidates, and comma-separated rotation
  secrets. Comparison is constant-time (``hmac.compare_digest``).
- Svix verification mirrors the Worker's Resend mailhook path: secrets are
  ``whsec_`` + base64, signed content is ``"<id>.<timestamp>.<body>"``, and
  the same +/-300 s window applies.
- A2A dispatch extends the PipeFish scheme with a nonce segment
  (``"<timestamp>.<nonce>." || body``) so a captured dispatch cannot be
  replayed inside the window; nonces are single-use in a replay store.

State stores here are in-memory: correct for development and tests, single
process only. The interfaces are the contract a durable backend drops
into in Phase 2.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets as _secrets
import time
from dataclasses import dataclass, field

from .errors import AuthError, ConflictError, ForbiddenError, RateLimitError

TIMESTAMP_PATTERN = re.compile(r"^\d{1,12}$")
MAX_SIGNATURE_CANDIDATES = 4


@dataclass(frozen=True)
class VerifyResult:
    valid: bool
    reason: str = ""


def _hmac_hex(secret: str, content: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), content, hashlib.sha256).hexdigest()


def sign_pipefish(secret: str, body: bytes, *, timestamp: int | None = None) -> str:
    """Produce an ``X-PipeFish-Signature`` header value (Worker scheme)."""
    ts = int(time.time()) if timestamp is None else timestamp
    signature = _hmac_hex(secret, f"{ts}.".encode("utf-8") + body)
    return f"t={ts},v1={signature}"


def verify_pipefish(
    secrets: list[str],
    body: bytes,
    header: str | None,
    *,
    tolerance: int = 300,
    now: int | None = None,
) -> VerifyResult:
    """Verify a PipeFish HMAC header exactly as the Worker does."""
    if not secrets:
        return VerifyResult(False, "no signing secret configured")
    if not header:
        return VerifyResult(False, "Missing X-PipeFish-Signature header")
    timestamps: list[str] = []
    candidates: list[str] = []
    for item in header.split(","):
        key, sep, value = item.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "t":
            timestamps.append(value)
        elif key == "v1" and re.fullmatch(r"[0-9a-fA-F]{64}", value):
            candidates.append(value.lower())
    candidates = candidates[:MAX_SIGNATURE_CANDIDATES]
    if len(timestamps) != 1 or not TIMESTAMP_PATTERN.match(timestamps[0]) or not candidates:
        return VerifyResult(
            False, "Malformed signature header. Expected format: t={unix_seconds},v1={hex_sha256}"
        )
    timestamp = int(timestamps[0])
    current = int(time.time()) if now is None else now
    drift = abs(current - timestamp)
    if drift > tolerance:
        return VerifyResult(
            False, f"Timestamp outside tolerance (drift: {drift}s > {tolerance}s)"
        )
    expected_prefix = f"{timestamp}.".encode("utf-8")
    for secret in secrets:
        expected = _hmac_hex(secret, expected_prefix + body)
        for candidate in candidates:
            if hmac.compare_digest(expected, candidate):
                return VerifyResult(True)
    return VerifyResult(False, "HMAC signature mismatch")


def _decode_svix_secret(secret: str) -> bytes | None:
    encoded = secret[len("whsec_"):] if secret.startswith("whsec_") else secret
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, base64.binascii.Error):
        return None


def verify_svix(
    secrets: list[str],
    body: bytes,
    *,
    msg_id: str | None,
    timestamp_header: str | None,
    signature_header: str | None,
    tolerance: int = 300,
    now: int | None = None,
) -> VerifyResult:
    """Verify a Svix/Standard-Webhooks signature (Resend mailhook scheme)."""
    if not msg_id or not timestamp_header or not signature_header:
        return VerifyResult(False, "Missing svix-id, svix-timestamp or svix-signature header")
    if not TIMESTAMP_PATTERN.match(timestamp_header):
        return VerifyResult(False, "Malformed svix-timestamp header. Expected {unix_seconds}")
    timestamp = int(timestamp_header)
    current = int(time.time()) if now is None else now
    drift = abs(current - timestamp)
    if drift > tolerance:
        return VerifyResult(
            False, f"Timestamp outside tolerance (drift: {drift}s > {tolerance}s)"
        )
    provided: list[bytes] = []
    for entry in signature_header.split():
        version, sep, value = entry.partition(",")
        if not sep or version != "v1":
            continue
        try:
            raw = base64.b64decode(value, validate=True)
        except (ValueError, base64.binascii.Error):
            continue
        if len(raw) == 32:
            provided.append(raw)
        if len(provided) == MAX_SIGNATURE_CANDIDATES:
            break
    if not provided:
        return VerifyResult(
            False, "Malformed svix-signature header. Expected v1,{base64_hmac_sha256}"
        )
    signed = f"{msg_id}.{timestamp}.".encode("utf-8") + body
    for secret in secrets:
        key = _decode_svix_secret(secret)
        if key is None:
            continue
        expected = hmac.new(key, signed, hashlib.sha256).digest()
        for candidate in provided:
            if hmac.compare_digest(expected, candidate):
                return VerifyResult(True)
    return VerifyResult(False, "Svix signature mismatch")


# ---------------------------------------------------------------------------
# A2A signing: PipeFish scheme + nonce segment for replay resistance.
# ---------------------------------------------------------------------------


def sign_a2a(
    secret: str, body: bytes, *, timestamp: int | None = None, nonce: str | None = None
) -> dict[str, str]:
    """Sign an outbound A2A dispatch. Returns the headers to send."""
    ts = int(time.time()) if timestamp is None else timestamp
    nonce = nonce or _secrets.token_hex(16)
    signature = _hmac_hex(secret, f"{ts}.{nonce}.".encode("utf-8") + body)
    return {
        "X-PipeFish-Timestamp": str(ts),
        "X-PipeFish-Nonce": nonce,
        "X-PipeFish-Signature": f"t={ts},v1={signature}",
    }


def verify_a2a(
    secrets: list[str],
    body: bytes,
    *,
    timestamp_header: str | None,
    nonce: str | None,
    signature_header: str | None,
    replay_store: "ReplayStore",
    tolerance: int = 300,
    now: int | None = None,
) -> VerifyResult:
    """Verify an inbound A2A dispatch, consuming its nonce on success."""
    if not secrets:
        return VerifyResult(False, "no signing secret configured")
    if not timestamp_header or not nonce or not signature_header:
        return VerifyResult(False, "Missing A2A timestamp, nonce or signature header")
    if not TIMESTAMP_PATTERN.match(timestamp_header):
        return VerifyResult(False, "Malformed A2A timestamp header")
    timestamp = int(timestamp_header)
    current = int(time.time()) if now is None else now
    drift = abs(current - timestamp)
    if drift > tolerance:
        return VerifyResult(
            False, f"Timestamp outside tolerance (drift: {drift}s > {tolerance}s)"
        )
    match = re.search(r"v1=([0-9a-fA-F]{64})", signature_header)
    if not match:
        return VerifyResult(False, "Malformed A2A signature header")
    candidate = match.group(1).lower()
    signed = f"{timestamp}.{nonce}.".encode("utf-8") + body
    for secret in secrets:
        if hmac.compare_digest(_hmac_hex(secret, signed), candidate):
            if not replay_store.check_and_record(nonce, expires_at=timestamp + tolerance, now=current):
                return VerifyResult(False, "Nonce already used (replay)")
            return VerifyResult(True)
    return VerifyResult(False, "A2A signature mismatch")


class ReplayStore:
    """Single-use nonce registry. In-memory = single process only."""

    def __init__(self) -> None:
        self._nonces: dict[str, int] = {}

    def check_and_record(self, nonce: str, *, expires_at: int,
                         now: int | None = None) -> bool:
        current = int(time.time()) if now is None else now
        self._nonces = {n: exp for n, exp in self._nonces.items() if exp >= current}
        if nonce in self._nonces:
            return False
        self._nonces[nonce] = expires_at
        return True


# ---------------------------------------------------------------------------
# Bearer auth. The tenant is derived from server config, never the payload.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Principal:
    subject: str
    tenant_id: str
    scopes: list[str]

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes and "admin" not in self.scopes:
            raise ForbiddenError(f"missing required scope: {scope}")


def authenticate(authorization: str | None, *, tokens: list[str], tenant_id: str,
                 scopes: list[str]) -> Principal:
    """Validate an ``Authorization: Bearer <token>`` header, constant-time."""
    if not tokens:
        raise AuthError("no API token configured on the server (fail closed)")
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthError("missing bearer token")
    presented = authorization[len("Bearer "):].strip()
    if not presented:
        raise AuthError("missing bearer token")
    for token in tokens:
        if hmac.compare_digest(presented, token):
            return Principal(subject="api-client", tenant_id=tenant_id, scopes=list(scopes))
    raise AuthError("invalid bearer token")


# ---------------------------------------------------------------------------
# Idempotency: same key + same payload replays; same key + different
# payload (or route/tenant) is a conflict. In-memory = single process.
# ---------------------------------------------------------------------------


def payload_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


@dataclass
class IdempotencyRecord:
    request_hash: str
    status_code: int
    response_body: bytes


class IdempotencyStore:
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str], IdempotencyRecord] = {}

    def lookup(self, tenant: str, route: str, key: str) -> IdempotencyRecord | None:
        return self._records.get((tenant, route, key))

    def begin(self, tenant: str, route: str, key: str, request_hash: str) -> IdempotencyRecord | None:
        """Return the stored record for a true replay; raise on conflict."""
        existing = self.lookup(tenant, route, key)
        if existing is None:
            return None
        if existing.request_hash != request_hash:
            raise ConflictError(
                "Idempotency-Key was already used with a different payload"
            )
        return existing

    def complete(
        self, tenant: str, route: str, key: str, request_hash: str,
        status_code: int, response_body: bytes,
    ) -> None:
        self._records[(tenant, route, key)] = IdempotencyRecord(
            request_hash=request_hash, status_code=status_code, response_body=response_body
        )


# ---------------------------------------------------------------------------
# Rate limiting. Buckets are keyed on (tenant, route template) - never the
# raw path - so varying an identifier in the URL cannot mint fresh buckets.
# ---------------------------------------------------------------------------


@dataclass
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    """Token-bucket limiter behind a small interface (Phase 2: durable)."""

    def __init__(self, *, per_minute: int) -> None:
        self._rate = per_minute / 60.0
        self._capacity = float(per_minute)
        self._buckets: dict[tuple[str, str], _Bucket] = {}

    def check(self, tenant: str, route_template: str) -> None:
        now = time.monotonic()
        key = (tenant, route_template)
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket(tokens=self._capacity, updated=now)
            self._buckets[key] = bucket
        bucket.tokens = min(
            self._capacity, bucket.tokens + (now - bucket.updated) * self._rate
        )
        bucket.updated = now
        if bucket.tokens < 1:
            raise RateLimitError(f"rate limit exceeded for {route_template}")
        bucket.tokens -= 1


@dataclass
class SecurityServices:
    """Bundle of the shared security primitives for one server process."""

    replay_store: ReplayStore = field(default_factory=ReplayStore)
    idempotency_store: IdempotencyStore = field(default_factory=IdempotencyStore)
    rate_limiter: RateLimiter | None = None
