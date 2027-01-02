"""Connector tests with mocked httpx transports."""

import os
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx

from server.errors import ConfigError
from server.integrations.base import ConnectorError
from server.integrations.generic import GenericRestConnector
from server.integrations.resend import ResendConnector


def client_with(handler) -> httpx.Client:
    return httpx.Client(base_url="https://api.example",
                        transport=httpx.MockTransport(handler))


class ResendTest(unittest.TestCase):
    def test_send_email_shape_and_headers(self) -> None:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["auth"] = request.headers.get("authorization")
            captured["idem"] = request.headers.get("idempotency-key")
            captured["path"] = request.url.path
            return httpx.Response(200, json={"id": "em_123"})

        with unittest.mock.patch.dict(os.environ, {"RESEND_API_KEY": "re_test_key"}):
            connector = ResendConnector(client=client_with(handler))
            result = connector.send_email(sender="a@x.io", to="b@y.io",
                                          subject="Hi", text="hello",
                                          idempotency_key="fixed-key")
        self.assertEqual(result, {"id": "em_123"})
        self.assertEqual(captured["auth"], "Bearer re_test_key")
        self.assertEqual(captured["idem"], "fixed-key")
        self.assertEqual(captured["path"], "/emails")

    def test_missing_key_fails_closed(self) -> None:
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError):
                ResendConnector(client=client_with(lambda r: httpx.Response(200)))


class RetryAndErrorTest(unittest.TestCase):
    def test_retries_on_429_then_succeeds(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(429, json={"name": "rate_limit"},
                                      headers={"Retry-After": "0"})
            return httpx.Response(200, json={"ok": True})

        connector = GenericRestConnector(
            base_url="https://api.example", client=client_with(handler),
            sleeper=lambda _: None,
        )
        self.assertEqual(connector.get("/things"), {"ok": True})
        self.assertEqual(calls["n"], 2)

    def test_error_mapping_is_structured(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(422, json={"name": "validation_error"})

        connector = GenericRestConnector(
            base_url="https://api.example", client=client_with(handler),
            sleeper=lambda _: None,
        )
        with self.assertRaises(ConnectorError) as ctx:
            connector.post("/things", json_body={})
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.upstream_code, "validation_error")


if __name__ == "__main__":
    unittest.main()
