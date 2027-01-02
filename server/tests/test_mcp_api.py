"""MCP tool tests and FastAPI surface tests (TestClient)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient

from server.api import create_app
from server.config import ServerConfig
from server.db.sqlite_adapter import SQLiteAdapter
from server.mcp_server import McpServer, create_http_app
from server.security import sign_a2a

TOKEN = "test-api-token-0123456789abcdef"
A2A_SECRET = "test-a2a-secret-0123456789abcdef"


def make_config(**overrides) -> ServerConfig:
    base = dict(
        environment="test", tenant_id="tenant-a", api_token=TOKEN,
        a2a_secret=A2A_SECRET,
        scopes=["db:read", "agents:read", "a2a:read", "a2a:write"],
    )
    base.update(overrides)
    return ServerConfig(**base)


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "api.db")
        admin = SQLiteAdapter(self.db_path, read_only=False)
        admin.run_admin("CREATE TABLE leads (id INTEGER PRIMARY KEY, email TEXT)")
        admin.run_admin("INSERT INTO leads (email) VALUES (?)", ["a@example.com"])
        self.registry = {"sqlite": SQLiteAdapter(self.db_path)}
        self.config = make_config()

    def tearDown(self) -> None:
        self.tmp.cleanup()


class McpToolsTest(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.server = McpServer(config=self.config, registry=self.registry)

    def rpc(self, method: str, params: dict | None = None) -> dict:
        response = self.server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        )
        assert response is not None
        return response

    def test_initialize_and_tools_list(self) -> None:
        init = self.rpc("initialize")
        self.assertEqual(init["result"]["serverInfo"]["name"],
                         "pipefish-labs-server-platform")
        tools = self.rpc("tools/list")["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertIn("db_query", names)
        self.assertNotIn("vault_lease_issue", names)  # the stub tool is gone

    def test_list_agents_tool_counts_30(self) -> None:
        import json

        result = self.rpc("tools/call", {"name": "list_agents", "arguments": {}})
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["total_agents"], 30)

    def test_db_tools_against_real_sqlite(self) -> None:
        import json

        result = self.rpc("tools/call", {
            "name": "db_query",
            "arguments": {"database": "sqlite",
                          "sql": "SELECT email FROM leads WHERE id = ?", "params": [1]},
        })
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(payload["rows"], [{"email": "a@example.com"}])
        rejected = self.rpc("tools/call", {
            "name": "db_query",
            "arguments": {"database": "sqlite", "sql": "DELETE FROM leads"},
        })
        payload = json.loads(rejected["result"]["content"][0]["text"])
        self.assertTrue(rejected["result"]["isError"])
        self.assertEqual(payload["error"], "query_rejected")

    def test_verify_webhook_tool(self) -> None:
        import json

        from server.security import sign_pipefish

        body = '{"event":"ping"}'
        header = sign_pipefish(A2A_SECRET, body.encode())
        result = self.rpc("tools/call", {
            "name": "verify_webhook_signature",
            "arguments": {"body": body, "signature_header": header},
        })
        payload = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(payload["valid"])

    def test_http_transport_requires_bearer(self) -> None:
        client = TestClient(create_http_app(self.server))
        denied = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                           "method": "tools/list"})
        self.assertEqual(denied.status_code, 401)
        allowed = client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        self.assertEqual(allowed.status_code, 200)


class ApiTest(Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(config=self.config, registry=self.registry))
        self.auth = {"Authorization": f"Bearer {TOKEN}"}

    def test_health_public_and_agents_protected(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/agents").status_code, 401)
        response = self.client.get("/agents", headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 30)

    def test_agent_card_is_public_with_30_skills(self) -> None:
        response = self.client.get("/.well-known/agent-card.json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["skills"]), 30)

    def test_ready_and_db_endpoints(self) -> None:
        self.assertEqual(self.client.get("/ready", headers=self.auth).status_code, 200)
        tables = self.client.get("/db/sqlite/tables", headers=self.auth)
        self.assertEqual(tables.json()["tables"], ["leads"])
        described = self.client.get("/db/sqlite/tables/leads", headers=self.auth)
        self.assertEqual([c["name"] for c in described.json()["columns"]], ["id", "email"])
        self.assertEqual(
            self.client.get("/db/nope/tables", headers=self.auth).status_code, 404
        )

    def test_query_endpoint_enforces_read_only(self) -> None:
        ok = self.client.post("/db/sqlite/query", headers=self.auth,
                              json={"sql": "SELECT email FROM leads"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["rows"], [{"email": "a@example.com"}])
        for sql in ("INSERT INTO leads (email) VALUES ('x@example.com')",
                    "DELETE FROM leads", "DROP TABLE leads"):
            rejected = self.client.post("/db/sqlite/query", headers=self.auth,
                                        json={"sql": sql})
            self.assertEqual(rejected.status_code, 400, sql)
        still = self.client.post("/db/sqlite/query", headers=self.auth,
                                 json={"sql": "SELECT COUNT(*) AS n FROM leads"})
        self.assertEqual(still.json()["rows"], [{"n": 1}])

    def test_task_create_idempotency_replay_and_conflict(self) -> None:
        headers = {**self.auth, "Idempotency-Key": "key-1"}
        body = {"agent_key": "receptionist", "payload": {"lead": "abc"},
                "tenant_id": "someone-else"}  # payload tenant must be ignored
        first = self.client.post("/a2a/tasks", headers=headers, json=body)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json()["tenant_id"], "tenant-a")
        replay = self.client.post("/a2a/tasks", headers=headers, json=body)
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay.headers.get("idempotency-replayed"), "true")
        self.assertEqual(replay.json()["id"], first.json()["id"])
        listing = self.client.get("/a2a/tasks", headers=self.auth)
        self.assertEqual(len(listing.json()["tasks"]), 1)  # no second execution
        conflict = self.client.post(
            "/a2a/tasks", headers=headers,
            json={"agent_key": "sales", "payload": {}},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_task_lifecycle_via_api(self) -> None:
        created = self.client.post("/a2a/tasks", headers=self.auth,
                                   json={"agent_key": "sales", "payload": {}})
        task_id = created.json()["id"]
        moved = self.client.post(f"/a2a/tasks/{task_id}/transition", headers=self.auth,
                                 json={"state": "working"})
        self.assertEqual(moved.json()["state"], "working")
        illegal = self.client.post(f"/a2a/tasks/{task_id}/transition", headers=self.auth,
                                   json={"state": "submitted"})
        self.assertEqual(illegal.status_code, 409)
        missing = self.client.get("/a2a/tasks/task_nope", headers=self.auth)
        self.assertEqual(missing.status_code, 404)

    def test_inbox_requires_valid_signature(self) -> None:
        body = b'{"agent_key": "receptionist", "payload": {"lead": "z"}}'
        unsigned = self.client.post("/a2a/inbox", content=body,
                                    headers={"Content-Type": "application/json"})
        self.assertEqual(unsigned.status_code, 401)
        headers = sign_a2a(A2A_SECRET, body)
        headers["Content-Type"] = "application/json"
        accepted = self.client.post("/a2a/inbox", content=body, headers=headers)
        self.assertEqual(accepted.status_code, 202)
        replay = self.client.post("/a2a/inbox", content=body, headers=headers)
        self.assertEqual(replay.status_code, 401)  # nonce already consumed

    def test_rate_limit_uses_route_template_not_raw_path(self) -> None:
        config = make_config(rate_limit_per_minute=3)
        client = TestClient(create_app(config=config, registry=self.registry))
        codes = [
            client.get(f"/agents/{key}", headers=self.auth).status_code
            for key in ("sales", "crypto", "trend", "erp")
        ]
        # 3 allowed across DIFFERENT path segments, 4th is limited: the
        # bucket is the route template /agents/{key}, not the raw path.
        self.assertEqual(codes, [200, 200, 200, 429])


if __name__ == "__main__":
    unittest.main()
