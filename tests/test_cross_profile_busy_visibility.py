import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

from vibeone import AgyACPManager, CodexAppServerManager, SessionStore  # noqa: E402


class CrossProfileBusyVisibilityTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = SessionStore(self.root / "test.db")
        self.clients = set()
        self.client_views = {}

        self.agy_mgr = AgyACPManager(
            str(self.root),
            self.store,
            profile="agy2",
            clients=self.clients,
            client_views=self.client_views,
        )
        self.codex_mgr = CodexAppServerManager(
            str(self.root),
            self.store,
            profile="codex",
            clients=self.clients,
            client_views=self.client_views,
        )

        for mgr in (self.agy_mgr, self.codex_mgr):
            mgr.connected = True
            mgr.start = AsyncMock()
            mgr.broadcast = AsyncMock()
            mgr.broadcast_status = AsyncMock()

        self.agy_mgr._send_request = AsyncMock(return_value={"sessions": []})
        self.codex_mgr._send_request = AsyncMock(return_value={"data": []})

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    async def test_other_profile_list_sessions_does_not_reclaim_codex_empty_session(self) -> None:
        self.codex_mgr.session_id = "codex_empty_1"
        self.codex_mgr._get_or_create_runtime("codex_empty_1", workdir=str(self.root), title="新会话")
        self.codex_mgr._set_profile_session_id("codex_empty_1")
        self.store.upsert_session(
            "codex_empty_1", str(self.root), "新会话", updated_at=0.0, touch=False, profile="codex"
        )
        self.codex_mgr._mark_session_empty("codex_empty_1")

        self.agy_mgr.session_id = "agy_active_1"
        self.store.upsert_session("agy_active_1", str(self.root), "AGY 1", touch=True, profile="agy2")
        self.store.upsert_item("agy_active_1", {"id": "u1", "type": "user", "text": "hi", "ts": 1.0})

        await self.agy_mgr.list_sessions(active_session_id="agy_active_1")

        self.assertNotIn("codex_empty_1", self.agy_mgr._get_hidden_sessions())
        self.assertIn("codex_empty_1", self.codex_mgr._get_empty_sessions())

    async def test_codex_list_sessions_does_not_reclaim_agy_empty_session_but_reclaims_own(self) -> None:
        self.agy_mgr.session_id = "agy_empty_1"
        self.agy_mgr._set_profile_session_id("agy_empty_1")
        self.store.upsert_session(
            "agy_empty_1", str(self.root), "新会话", updated_at=0.0, touch=False, profile="agy2"
        )
        self.agy_mgr._mark_session_empty("agy_empty_1")

        self.codex_mgr.session_id = "codex_cur"
        self.store.upsert_session("codex_cur", str(self.root), "Current", touch=True, profile="codex")
        self.store.upsert_item("codex_cur", {"id": "u_c", "type": "user", "text": "ok", "ts": 1.0})

        # Abandoned empty session owned by codex itself should still be reclaimed
        self.store.upsert_session(
            "codex_abandoned", str(self.root), "新会话", updated_at=0.0, touch=False, profile="codex"
        )
        self.codex_mgr._mark_session_empty("codex_abandoned")

        await self.codex_mgr.list_sessions(active_session_id="codex_cur")

        hidden = self.codex_mgr._get_hidden_sessions()
        self.assertNotIn("agy_empty_1", hidden)
        self.assertIn("codex_abandoned", hidden)

    async def test_start_prompt_turn_unhides_session_and_completes_codex_turn(self) -> None:
        sid = "codex_hidden_turn"
        self.codex_mgr.session_id = sid
        self.codex_mgr._get_or_create_runtime(sid, workdir=str(self.root), title="新会话")
        self.codex_mgr._add_hidden_sessions({sid})
        self.codex_mgr._add_archived_sessions({sid})

        async def fake_codex_req(method, params=None, timeout=None):
            if method == "turn/start":
                async def _emit():
                    await self.codex_mgr._handle_codex_notification(
                        "item/agentMessage/delta",
                        {"threadId": sid, "itemId": "m1", "delta": "回复成功"},
                    )
                    await self.codex_mgr._handle_codex_notification(
                        "turn/completed",
                        {"threadId": sid, "turn": {"id": "t1", "status": "completed"}},
                    )

                asyncio.create_task(_emit())
                return {"turn": {"id": "t1"}}
            return {}

        self.codex_mgr._send_request = AsyncMock(side_effect=fake_codex_req)
        await self.codex_mgr.send_prompt("测试消息", sid=sid)
        rt = self.codex_mgr._runtimes[sid]
        self.assertIsNotNone(rt.prompt_task)
        await asyncio.wait_for(rt.prompt_task, timeout=2.0)

        self.assertFalse(rt.is_busy)
        self.assertNotIn(sid, self.codex_mgr._get_hidden_sessions())
        self.assertNotIn(sid, self.codex_mgr._get_archived_sessions())
        self.assertTrue(any(it.get("type") == "assistant" and "回复成功" in it.get("text", "") for it in rt.items))

    async def test_codex_hidden_notification_still_resolves_turn_future_for_removed_session(self) -> None:
        sid = "codex_removed_mid_turn"
        self.codex_mgr._add_hidden_sessions({sid})
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.codex_mgr._turn_futures[sid] = fut

        await self.codex_mgr._handle_codex_notification(
            "turn/completed",
            {"threadId": sid, "turn": {"id": "t_rm", "status": "interrupted"}},
        )
        self.assertTrue(fut.done())
        self.assertEqual(fut.result()["status"], "interrupted")

    async def test_list_sessions_never_hides_busy_or_pending_permission_runtimes(self) -> None:
        for mgr, prof, sid in (
            (self.codex_mgr, "codex", "codex_busy_hidden"),
            (self.agy_mgr, "agy2", "agy_busy_hidden"),
        ):
            mgr.session_id = f"{prof}_other"
            rt = mgr._get_or_create_runtime(sid, workdir=str(self.root), title="后台运行任务")
            rt.is_busy = True
            self.store.upsert_session(sid, str(self.root), "后台运行任务", touch=True, profile=prof)
            mgr._add_hidden_sessions({sid})
            mgr._add_archived_sessions({sid})

            listed = await mgr.list_sessions(active_session_id=mgr.session_id, include_archived=True)
            match = [s for s in listed if s["session_id"] == sid]
            self.assertEqual(len(match), 1)
            self.assertTrue(match[0]["is_busy"])
            self.assertFalse(match[0]["is_archived"])


if __name__ == "__main__":
    unittest.main()
