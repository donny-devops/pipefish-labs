"""A2A lifecycle, tenant scoping, card, and signed dispatch tests."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from server.a2a import A2ADispatcher, AgentCard, InMemoryTaskStore, new_task
from server.errors import ConflictError, NotFoundError
from server.roster import list_agents
from server.security import ReplayStore

SECRET = "a2a-unit-test-secret-0123456789"


class LifecycleTest(unittest.TestCase):
    def test_transitions(self) -> None:
        task = new_task("t1", "receptionist", {"x": 1})
        self.assertEqual(task.state, "submitted")
        task.transition("working")
        task.transition("completed", result={"ok": True})
        self.assertEqual(task.result, {"ok": True})
        with self.assertRaises(ConflictError):
            task.transition("working")

    def test_illegal_skip_rejected(self) -> None:
        task = new_task("t1", "receptionist", {})
        with self.assertRaises(ConflictError):
            task.transition("completed")


class TenantScopeTest(unittest.TestCase):
    def test_cross_tenant_read_is_not_found(self) -> None:
        store = InMemoryTaskStore()
        task = store.create(new_task("tenant-a", "sales", {}))
        self.assertEqual(store.get("tenant-a", task.id).id, task.id)
        with self.assertRaises(NotFoundError):
            store.get("tenant-b", task.id)
        self.assertEqual(store.list("tenant-b"), [])


class CardTest(unittest.TestCase):
    def test_card_lists_all_30_agents(self) -> None:
        agents = [
            {"key": a.key, "title": a.title, "domain": a.domain, "mode": a.mode}
            for a in list_agents()
        ]
        card = AgentCard().to_dict(agents)
        self.assertEqual(len(card["skills"]), 30)
        keys = {s["id"] for s in card["skills"]}
        self.assertLessEqual(
            {"supportdesk", "billingops", "onboarding", "privacyops"}, keys)


class FakeResponse:
    content = b'{"received": true}'

    def raise_for_status(self) -> None:
        pass

    def json(self):
        return {"received": True}


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def post(self, url, *, content, headers):
        self.calls.append({"url": url, "content": content, "headers": headers})
        return FakeResponse()


class DispatchRoundTripTest(unittest.TestCase):
    def test_dispatch_then_verify_then_replay_rejected(self) -> None:
        client = FakeClient()
        sender = A2ADispatcher(secrets=[SECRET], client=client)
        task = new_task("t1", "receptionist", {"lead": "abc"})
        sender.dispatch("https://peer.example/a2a/inbox", task)
        call = client.calls[0]
        receiver = A2ADispatcher(secrets=[SECRET], replay_store=ReplayStore())
        result = receiver.verify_inbound(call["content"], call["headers"])
        self.assertTrue(result.valid, result.reason)
        replay = receiver.verify_inbound(call["content"], call["headers"])
        self.assertFalse(replay.valid)  # nonce is single-use
        # The signed body is exactly the task document.
        self.assertEqual(json.loads(call["content"])["agent_key"], "receptionist")

    def test_dispatcher_requires_secret(self) -> None:
        with self.assertRaises(Exception):
            A2ADispatcher(secrets=[])


if __name__ == "__main__":
    unittest.main()
