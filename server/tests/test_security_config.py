"""Security primitives + config validation, including adversarial cases."""

import base64
import hashlib
import hmac
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from server.config import ServerConfig
from server.errors import AuthError, ConfigError, ConflictError, RateLimitError
from server.security import (
    IdempotencyStore,
    RateLimiter,
    ReplayStore,
    authenticate,
    payload_hash,
    sign_a2a,
    sign_pipefish,
    verify_a2a,
    verify_pipefish,
    verify_svix,
)

SECRET = "unit-test-signing-secret-0123456789"


class PipeFishSignatureTest(unittest.TestCase):
    def test_round_trip_and_tamper(self) -> None:
        body = b'{"event":"ping"}'
        header = sign_pipefish(SECRET, body, timestamp=1_700_000_000)
        ok = verify_pipefish([SECRET], body, header, now=1_700_000_000)
        self.assertTrue(ok.valid)
        bad = verify_pipefish([SECRET], body + b"x", header, now=1_700_000_000)
        self.assertFalse(bad.valid)

    def test_stale_timestamp_rejected(self) -> None:
        header = sign_pipefish(SECRET, b"{}", timestamp=1_700_000_000)
        result = verify_pipefish([SECRET], b"{}", header, now=1_700_000_000 + 301)
        self.assertFalse(result.valid)
        self.assertIn("outside tolerance", result.reason)

    def test_rotation_secret_accepted_and_missing_secret_fails(self) -> None:
        header = sign_pipefish("old-secret", b"{}", timestamp=1_700_000_000)
        self.assertTrue(
            verify_pipefish(["new-secret", "old-secret"], b"{}", header,
                            now=1_700_000_000).valid
        )
        self.assertFalse(verify_pipefish([], b"{}", header, now=1_700_000_000).valid)


class SvixSignatureTest(unittest.TestCase):
    def test_round_trip(self) -> None:
        key = b"k" * 32
        secret = "whsec_" + base64.b64encode(key).decode()
        body = b'{"type":"email.received"}'
        ts = "1700000000"
        signed = f"msg_1.{ts}.".encode() + body
        signature = base64.b64encode(
            hmac.new(key, signed, hashlib.sha256).digest()
        ).decode()
        result = verify_svix([secret], body, msg_id="msg_1", timestamp_header=ts,
                             signature_header=f"v1,{signature}", now=1_700_000_000)
        self.assertTrue(result.valid)


class A2ASignatureTest(unittest.TestCase):
    def test_round_trip_then_replay_rejected(self) -> None:
        store = ReplayStore()
        body = b'{"task":"x"}'
        headers = sign_a2a(SECRET, body, timestamp=1_700_000_000, nonce="nonce-1")
        kwargs = dict(
            timestamp_header=headers["X-PipeFish-Timestamp"],
            nonce=headers["X-PipeFish-Nonce"],
            signature_header=headers["X-PipeFish-Signature"],
            replay_store=store, now=1_700_000_000,
        )
        self.assertTrue(verify_a2a([SECRET], body, **kwargs).valid)
        replay = verify_a2a([SECRET], body, **kwargs)
        self.assertFalse(replay.valid)
        self.assertIn("replay", replay.reason)


class StoreTest(unittest.TestCase):
    def test_idempotency_replay_and_conflict(self) -> None:
        store = IdempotencyStore()
        digest = payload_hash(b'{"a":1}')
        self.assertIsNone(store.begin("t1", "POST /x", "k1", digest))
        store.complete("t1", "POST /x", "k1", digest, 201, b'{"ok":true}')
        record = store.begin("t1", "POST /x", "k1", digest)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.status_code, 201)
        with self.assertRaises(ConflictError):
            store.begin("t1", "POST /x", "k1", payload_hash(b'{"a":2}'))
        self.assertIsNone(store.begin("t2", "POST /x", "k1", digest))

    def test_rate_limiter(self) -> None:
        limiter = RateLimiter(per_minute=2)
        limiter.check("t1", "/agents/{key}")
        limiter.check("t1", "/agents/{key}")
        with self.assertRaises(RateLimitError):
            limiter.check("t1", "/agents/{key}")
        limiter.check("t2", "/agents/{key}")


class AuthTest(unittest.TestCase):
    def test_authenticate(self) -> None:
        principal = authenticate("Bearer tok", tokens=["tok"], tenant_id="t1",
                                 scopes=["db:read"])
        self.assertEqual(principal.tenant_id, "t1")
        with self.assertRaises(AuthError):
            authenticate("Bearer wrong", tokens=["tok"], tenant_id="t1", scopes=[])
        with self.assertRaises(AuthError):
            authenticate(None, tokens=["tok"], tenant_id="t1", scopes=[])
        with self.assertRaises(AuthError):
            authenticate("Bearer tok", tokens=[], tenant_id="t1", scopes=[])


class ConfigTest(unittest.TestCase):
    def test_production_requires_secrets(self) -> None:
        with self.assertRaises(ConfigError):
            ServerConfig.from_env({"PF_ENV": "production"})

    def test_placeholder_secret_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            ServerConfig.from_env({
                "PF_ENV": "production",
                "PF_API_TOKEN": "changeme",
                "PF_A2A_SECRET": "a" * 40,
            })

    def test_short_secret_rejected_in_production(self) -> None:
        with self.assertRaises(ConfigError):
            ServerConfig.from_env({
                "PF_ENV": "production",
                "PF_API_TOKEN": "short",
                "PF_A2A_SECRET": "b" * 40,
            })

    def test_scopes_must_be_a_json_list_of_strings(self) -> None:
        base = {"PF_ENV": "test", "PF_API_TOKEN": "t" * 20, "PF_A2A_SECRET": "s" * 20}
        with self.assertRaises(ConfigError):
            ServerConfig.from_env({**base, "PF_API_SCOPES": '"db:read"'})
        with self.assertRaises(ConfigError):
            ServerConfig.from_env({**base, "PF_API_SCOPES": '["db:read", 3]'})
        config = ServerConfig.from_env({**base, "PF_API_SCOPES": '["db:read"]'})
        self.assertEqual(config.scopes, ["db:read"])

    def test_valid_production_config(self) -> None:
        config = ServerConfig.from_env({
            "PF_ENV": "production",
            "PF_API_TOKEN": "a" * 40,
            "PF_A2A_SECRET": "b" * 40,
            "PF_TENANT_ID": "acme",
        })
        self.assertEqual(config.tenant_id, "acme")
        self.assertEqual(len(config.api_tokens), 1)


if __name__ == "__main__":
    unittest.main()
