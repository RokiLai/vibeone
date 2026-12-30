import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from vibeone.collaboration.engine import execute, new_session
from vibeone.engines import SessionRuntime


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = Mock()
        self.runtime = SessionRuntime("child", "/tmp")
        self.request = dict(title="scan", instruction="Review", allowed_paths=[],
                            acceptance_criteria=[], timeout_seconds=1)

    async def test_reject_reused_id(self):
        self.manager._session_lock = asyncio.Lock()
        self.manager._runtimes = {"child": self.runtime}
        self.manager._send_new_session_with_recovery = AsyncMock(return_value={"sessionId": "child"})
        with self.assertRaises(RuntimeError):
            await new_session(self.manager, "/tmp", "test")

    async def test_failure(self):
        self.manager.send_prompt = AsyncMock(return_value={"queued": True})
        with self.assertRaises(RuntimeError):
            await execute(self.manager, self.runtime, self.request)
        self.manager.send_prompt.return_value = {"queued": False}
        self.runtime.items = [{"type": "user"}, {"type": "assistant", "text": "partial"},
                              {"type": "error", "text": "private"}]
        self.runtime.prompt_task = asyncio.create_task(asyncio.sleep(0))
        self.assertEqual(await execute(self.manager, self.runtime, self.request), ("failed", ""))
        self.runtime.items = []
        self.assertEqual(await execute(self.manager, self.runtime, self.request), ("failed", ""))

    async def test_timeout_waits_for_stop(self):
        self.manager.send_prompt = AsyncMock(return_value={"queued": False})
        self.request["timeout_seconds"] = 0
        stop = asyncio.Event()
        turn = self.runtime.prompt_task = asyncio.create_task(stop.wait())
        self.manager.cancel_current_turn = AsyncMock(side_effect=lambda sid: stop.set())
        self.assertEqual(await execute(self.manager, self.runtime, self.request), ("timed_out", ""))
        self.manager.cancel_current_turn.assert_awaited_once_with(sid="child")
        self.assertTrue(turn.done())

    async def test_cancelled(self):
        self.manager.send_prompt = AsyncMock(return_value={"queued": False})
        self.runtime.prompt_task = asyncio.create_task(asyncio.sleep(1))
        self.runtime.prompt_task.cancel()
        self.assertEqual(await execute(self.manager, self.runtime, self.request), ("cancelled", ""))

    async def test_main_lifespan_is_separate(self):
        import server
        self.assertFalse(any(r.path.startswith("/v1/") for r in server.app.routes))
        manager = Mock()
        manager.stop = AsyncMock()
        with patch.object(server, "manager", manager), patch.object(server, "relay_bridge", None), \
                patch.object(server, "auth_flow_manager", AsyncMock()), \
                patch.object(server, "cleanup_orphan_uploads"), \
                patch.dict("os.environ", {"VIBEONE_DELEGATION_SESSION": ""}):
            async with server.lifespan(server.app):
                manager.schedule_prewarm.assert_called_once()
            manager.stop.assert_awaited_once()

    async def test_new_error_overrides_partial_and_old_reply(self):
        self.runtime.items = [{"type": "user"}, {"type": "assistant", "text": "old"}]

        async def send(prompt, sid):
            self.runtime.items.extend([{"type": "user"}, {"type": "assistant", "text": "partial"},
                                       {"type": "error", "text": "private"}])
            self.runtime.prompt_task = asyncio.create_task(asyncio.sleep(0))
            return {"queued": False}

        self.manager.send_prompt = AsyncMock(side_effect=send)
        self.assertEqual(await execute(self.manager, self.runtime, self.request), ("failed", ""))
