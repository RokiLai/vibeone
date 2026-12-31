"""Tests for Host->Relay push forwarding and multi-client approval deduplication."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from vibeone.approval_sync import (
    get_resolved_permission,
    record_permission_resolved,
    sync_duplicate_permission,
)
from vibeone.push import WebPushManager
from vibeone.relay_push import make_relay_push_notifier
from vibeone.store import SessionStore


class FakeRelayWs:
    def __init__(self):
        self.sent = []

    async def send(self, text: str):
        self.sent.append(json.loads(text))


class PushAndApprovalSyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_relay_push_notifier_forwards_zero_content_even_without_local_subs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "vibeone.db")
            pm = WebPushManager(store)
            pm.supported = False  # Even if local pywebpush disabled, relay notifier still runs

            ws = FakeRelayWs()
            bridge = SimpleNamespace(connected=True, _active_ws=ws)
            pm.set_relay_notifier(make_relay_push_notifier(bridge))
            self.assertTrue(pm.has_relay_notifier)

            res = await pm.send_notification(
                title="Secret Title",
                body="rm -rf /secret",
                session_id="sess_abc",
                profile="agy2",
                kind="permission",
            )
            self.assertTrue(res["relay_notified"])
            self.assertEqual(len(ws.sent), 1)
            frame = ws.sent[0]
            self.assertEqual(frame["type"], "push_notify")
            self.assertEqual(frame["kind"], "permission")
            self.assertEqual(frame["profile"], "agy2")
            self.assertEqual(frame["session_id"], "sess_abc")
            self.assertNotIn("Secret", json.dumps(frame))
            self.assertNotIn("rm -rf", json.dumps(frame))

    async def test_relay_push_notifier_skips_when_disconnected(self):
        ws = FakeRelayWs()
        bridge = SimpleNamespace(connected=False, _active_ws=ws)
        notifier = make_relay_push_notifier(bridge)
        ok = await notifier(kind="turn_end", profile="codex", session_id="s1")
        self.assertFalse(ok)
        self.assertEqual(ws.sent, [])

    async def test_approval_sync_records_and_converges_duplicate_clicks(self):
        mgr = SimpleNamespace()
        sent = []

        async def send_json(obj):
            sent.append(obj)
            return True

        # Unseen/expired permission
        await sync_duplicate_permission(mgr, "req_missing", send_json)
        self.assertEqual(sent[0]["type"], "permission_resolved")
        self.assertTrue(sent[0]["data"]["already_resolved"])
        self.assertEqual(sent[1]["type"], "toast")
        self.assertIn("已过期", sent[1]["data"]["message"])

        # Recorded permission from another device
        sent.clear()
        record_permission_resolved(mgr, "req_42", "allow", False)
        prev = get_resolved_permission(mgr, "req_42")
        self.assertIsNotNone(prev)
        self.assertEqual(prev["option_id"], "allow")

        await sync_duplicate_permission(mgr, "req_42", send_json)
        self.assertEqual(sent[0]["type"], "permission_resolved")
        self.assertEqual(sent[0]["data"]["key"], "req_42")
        self.assertEqual(sent[0]["data"]["option_id"], "allow")
        self.assertFalse(sent[0]["data"]["cancelled"])
        self.assertTrue(sent[0]["data"]["already_resolved"])
        self.assertIn("其他设备", sent[1]["data"]["message"])


if __name__ == "__main__":
    unittest.main()
