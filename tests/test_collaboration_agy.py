import asyncio
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from vibeone.collaboration import agy
from vibeone.collaboration.http_server import listener
from vibeone.engines import AgyACPManager, ProfileManagerPool, SessionRuntime
from vibeone.store import SessionStore

if __package__:
    from .test_collaboration_http import settings
else:
    from test_collaboration_http import settings


class RequestTests(unittest.TestCase):
    def parse(self, **fields):
        return agy.parse_reply(json.dumps(dict(vibeone="fresh", **fields)), "fresh")

    def test_fixed_routes(self):
        tid = "a" * 32
        for op, method in agy.ACTIONS.items():
            self.assertEqual(self.parse(op=op, id=tid), (method, f"tasks/{tid}/{op}", {}))
        self.assertEqual(self.parse(op="quota", profile="agy2"), ("GET", "agents/agy2?usage=true", {}))
        self.assertEqual(self.parse(op="tasks"), ("GET", "tasks", {}))
        self.assertEqual(self.parse(op="wait", data={"timeout": 999})[2]["timeout"], 60)
        self.assertEqual(self.parse(op="create", data={"agent": "local/codex"})[1], "tasks")
        self.assertEqual(agy.parse_reply('```json\n{"vibeone":"fresh","op":"agents"}\n```', "fresh"),
                         ("GET", "agents", {}))

    def test_wrong_marker_or_prose_is_never_executed(self):
        for text in ["{", "normal", '{"vibeone":"old","op":"agents"}',
                     'Example: {"vibeone":"fresh","op":"agents"}', '{"op":"agents"}']:
            self.assertIsNone(agy.parse_reply(text, "fresh"))

    def test_unsafe_routes_and_unexpected_parameters(self):
        for fields in [dict(op="quota", profile="../"), dict(op="quota", profile=".."),
                       dict(op="result", id="../"), dict(op="create", data=[]),
                       dict(op="agents", data={"secret": 1}), dict(op="http://example.com"),
                       dict(op="create", url="http://example.com"), dict(op=1)]:
            with self.assertRaises(ValueError):
                self.parse(**fields)


class BoundACPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SessionStore(Path(temp.name) / "db")
        self.addCleanup(self.store._conn.close)
        self.store.upsert_session("root", temp.name, "Parent", profile="agy")
        m = self.manager = AgyACPManager(temp.name, self.store, profile="agy")
        m.session_id = "root"
        m.connected = True
        self.rt = m._get_or_create_runtime("root", workdir=temp.name)
        self.rt.loaded_in_acp = self.rt.is_busy = True
        m.broadcast = AsyncMock()
        m.broadcast_status = AsyncMock()
        self.pool = Mock(spec=ProfileManagerPool, store=self.store)
        self.pool.get_manager.return_value = m
        self.pool.get_profiles_info.return_value = [
            dict(name="codex", backend="codex", busy_count=0, logged_in=True)
        ]
        self.env = settings("root", "unused")
        self.env.pop("VIBEONE_DELEGATION_SHA256")
        self.env["VIBEONE_DELEGATION_SKILL"] = "1"
        self.blocks = [{"type": "text", "text": "test"}]

    async def test_real_http_discovery_and_followup(self):
        prompts = []

        async def rpc(method, params, timeout):
            self.assertEqual(method, "session/prompt")
            self.assertEqual(params["sessionId"], "root")
            blocks = params["prompt"]
            prompts.append(blocks)
            if len(prompts) == 1:
                marker = re.search("first request: ([0-9a-f]+)", blocks[0]["text"])[1]
                reply = json.dumps({"vibeone": marker, "op": "agents"})
            else:
                reply = "done"
            self.rt.items.append({"type": "assistant", "text": reply})
            return {"stopReason": "end_turn"}

        self.manager._send_request = AsyncMock(side_effect=rpc)
        async with listener(self.pool, self.env):
            token = self.manager._delegation_binding._token
            await self.manager._run_prompt_turn("root", "list profiles")
            self.assertEqual(len(prompts), 2)
            self.assertIn("local/codex", str(prompts[1]))
            self.assertNotIn(token, str(prompts) + str(self.rt.items))
            self.assertEqual(self.rt.items[-1]["text"], "done")
            self.assertFalse(self.rt.is_busy)
        self.assertFalse(hasattr(self.manager, "_delegation_binding"))

    async def test_unbound_thread_unchanged(self):
        other = SessionRuntime("sibling", self.rt.workdir)
        other.is_busy = True
        self.manager._runtimes["sibling"] = other
        self.manager._send_request = AsyncMock(return_value={"stopReason": "end_turn"})
        async with listener(self.pool, self.env):
            await agy.send_prompt(self.manager, other, self.blocks)
            self.manager._send_request.assert_awaited_once_with(
                "session/prompt", {"sessionId": "sibling", "prompt": self.blocks}, timeout=None)

    async def test_skip_stale_or_cancelled_reply(self):
        self.rt.items.append({"type": "assistant", "text": "old"})
        self.manager._send_request = AsyncMock(return_value={"stopReason": "end_turn"})
        async with listener(self.pool, self.env):
            patched = patch.object(agy, "_request")
            forward = patched.start()
            self.addCleanup(patched.stop)
            await agy.send_prompt(self.manager, self.rt, self.blocks)
            self.manager._send_request.return_value = {"stopReason": "cancelled"}
            await agy.send_prompt(self.manager, self.rt, self.blocks)
            self.rt.cancel_requested = True
            self.assertEqual(await agy.send_prompt(self.manager, self.rt, self.blocks),
                             {"stopReason": "cancelled"})
            forward.assert_not_called()

    async def test_bounded_loop_and_idempotency(self):
        async def rpc(method, params, timeout):
            guide = params["prompt"][0]["text"]
            found = re.search(r"(?:first request|request marker): ([0-9a-f]+)", guide)
            reply = json.dumps({"vibeone": found[1], "op": "create"}) if found else "finished"
            self.rt.items.append({"type": "assistant", "text": reply})
            return {"stopReason": "end_turn"}

        self.manager._send_request = AsyncMock(side_effect=rpc)
        with patch.object(agy, "MAX_CALLS", 2), patch.object(agy, "_request", return_value={}) as forward:
            async with listener(self.pool, self.env):
                await agy.send_prompt(self.manager, self.rt, self.blocks)
                self.assertEqual(forward.call_count, 2)
                self.assertEqual(forward.call_args_list[0].args[1], forward.call_args_list[1].args[1])
                self.assertEqual(self.rt.items[-1]["text"], "finished")

    async def test_deleted_parent_account_disables_listener(self):
        self.pool.get_manager.side_effect = ValueError("removed")
        async with listener(self.pool, self.env) as port:
            self.assertIsNone(port)

    async def test_http_rejection_and_bounded_history(self):
        async with listener(self.pool, self.env):
            b = self.manager._delegation_binding
            result = await agy._forward(b, self.rt, ("GET", "tasks", {}), "key")
            self.assertEqual(result, [])
            result = await agy._forward(b, self.rt, ("POST", "tasks", {}), "key")
            self.assertEqual(result["status"], 422)
            self.assertNotIn(b._token, str(result))
            with patch.object(agy.http.client, "HTTPConnection", side_effect=None) as client:
                client.return_value.request.side_effect = OSError("private")
                with self.assertRaisesRegex(RuntimeError, "Check task status"):
                    await agy._forward(b, self.rt, ("GET", "agents", {}), "key")
                client.return_value.close.assert_called_once()

    async def test_no_followup_if_cancelled_during_http(self):
        async def rpc(method, params, timeout):
            guide = params["prompt"][0]["text"]
            marker = re.search(r"first request: ([0-9a-f]+)", guide)[1]
            reply = json.dumps({"vibeone": marker, "op": "agents"})
            self.rt.items.append({"type": "assistant", "text": reply})
            return {"stopReason": "end_turn"}

        def stop(*args):
            self.rt.cancel_requested = True
            return []

        self.manager._send_request = AsyncMock(side_effect=rpc)
        with patch.object(agy, "_request", side_effect=stop):
            async with listener(self.pool, self.env):
                result = await agy.send_prompt(self.manager, self.rt, self.blocks)
                self.assertEqual(result["stopReason"], "cancelled")
                self.manager._send_request.assert_awaited_once()
