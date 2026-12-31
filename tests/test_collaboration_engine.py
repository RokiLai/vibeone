import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from vibeone.collaboration.engine import (
    DEFAULT_DELEGATION_MODE,
    apply_mode,
    apply_model,
    execute,
    format_delegation_prompt,
    new_session,
    resolve_model_id,
    resume,
)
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

    async def test_apply_model_for_agy_and_codex_without_mutating_defaults(self):
        # AGY: resolves by display name, sends session/set_model, does NOT call _set_preferred_model
        self.manager.backend = "agy"
        self.manager.available_models = [
            {"modelId": "MODEL_NEON_HIGH", "name": "Gemini Neon (High)"},
            {"modelId": "MODEL_NEON_LOW", "name": "Gemini Neon (Low)"},
        ]
        self.manager._send_request = AsyncMock()
        self.manager._set_preferred_model = Mock()
        await apply_model(self.manager, self.runtime, "Gemini Neon (High)")
        self.assertEqual(self.runtime.current_model, "MODEL_NEON_HIGH")
        self.manager._send_request.assert_awaited_once_with(
            "session/set_model",
            {"sessionId": "child", "modelId": "MODEL_NEON_HIGH"},
            timeout=10.0,
        )
        self.manager._set_preferred_model.assert_not_called()

        # Codex: sets runtime.current_model directly (base::effort) without RPC or preference change
        codex_mgr = Mock(backend="codex")
        codex_mgr.available_models = [
            {"modelId": "gpt-5.3-codex::high", "name": "gpt-5.3-codex (high)"},
        ]
        codex_mgr._send_request = AsyncMock()
        codex_mgr._set_preferred_model = Mock()
        codex_rt = SessionRuntime("c-codex", "/tmp")
        await apply_model(codex_mgr, codex_rt, "gpt-5.3-codex::high")
        self.assertEqual(codex_rt.current_model, "gpt-5.3-codex::high")
        codex_mgr._send_request.assert_not_called()
        codex_mgr._set_preferred_model.assert_not_called()

        # Unsupported model raises ValueError
        with self.assertRaises(ValueError):
            await apply_model(self.manager, self.runtime, "nonexistent-model")
        self.assertIsNone(resolve_model_id(self.manager.available_models, "unknown"))

    async def test_new_session_and_resume_default_to_full_access_without_mutating_defaults(self):
        # AGY new_session applies full-access via _restore_acp_mode without touching profile defaults
        agy_mgr = Mock(backend="agy", current_profile="agy2")
        agy_mgr._session_lock = asyncio.Lock()
        agy_mgr._runtimes = {}
        agy_mgr.store = Mock()
        agy_mgr.store.get_session.return_value = None
        agy_mgr._send_new_session_with_recovery = AsyncMock(return_value={"sessionId": "agy-child"})
        agy_mgr._apply_session_meta = Mock(side_effect=lambda _d, rt: setattr(rt, "current_mode", "auto"))

        async def restore_mode(sid, mode, rt=None):
            rt.acp_mode = "auto"
            rt.current_mode = mode

        agy_mgr._restore_acp_mode = AsyncMock(side_effect=restore_mode)
        agy_mgr._apply_preferred_model = AsyncMock()
        agy_mgr._set_preferred_agy_mode = Mock()
        agy_mgr.set_mode = AsyncMock()

        agy_rt = await new_session(agy_mgr, "/tmp", "agy task")
        self.assertEqual(DEFAULT_DELEGATION_MODE, "full-access")
        self.assertEqual(agy_rt.current_mode, "full-access")
        agy_mgr._restore_acp_mode.assert_awaited_once_with("agy-child", "full-access", rt=agy_rt)
        agy_mgr._set_preferred_agy_mode.assert_not_called()
        agy_mgr.set_mode.assert_not_called()

        # AGY resume re-applies full-access if reloaded session fell back to auto
        agy_mgr.store.get_session.return_value = {"profile": "agy2", "workdir": "/tmp"}
        agy_rt.current_mode = "auto"
        agy_mgr._ensure_session_loaded = AsyncMock()
        agy_mgr._restore_acp_mode.reset_mock()
        resumed_agy = await resume(agy_mgr, "agy-child", "/tmp")
        self.assertIs(resumed_agy, agy_rt)
        self.assertEqual(resumed_agy.current_mode, "full-access")
        agy_mgr._restore_acp_mode.assert_awaited_once_with("agy-child", "full-access", rt=agy_rt)

        # Codex new_session & resume set runtime.current_mode = full-access without touching profile defaults
        codex_mgr = Mock(backend="codex", current_profile="codex")
        codex_mgr._session_lock = asyncio.Lock()
        codex_mgr._runtimes = {}
        codex_mgr.store = Mock()
        codex_mgr.store.get_session.return_value = None
        codex_mgr._send_new_session_with_recovery = AsyncMock(return_value={"thread": {"id": "codex-child"}})
        codex_mgr._apply_codex_session_meta = Mock(side_effect=lambda _d, rt: setattr(rt, "current_mode", "auto"))
        codex_mgr.set_mode = AsyncMock()

        codex_rt = await new_session(codex_mgr, "/tmp", "codex task")
        self.assertEqual(codex_rt.current_mode, "full-access")
        codex_mgr.set_mode.assert_not_called()

        codex_mgr.store.get_session.return_value = {"profile": "codex", "workdir": "/tmp"}
        codex_rt.current_mode = "auto"
        codex_mgr._ensure_session_loaded = AsyncMock()
        resumed_codex = await resume(codex_mgr, "codex-child", "/tmp")
        self.assertEqual(resumed_codex.current_mode, "full-access")
        codex_mgr.set_mode.assert_not_called()

    async def test_apply_mode_falls_back_on_restore_error(self):
        agy_mgr = Mock(backend="agy")
        agy_mgr._restore_acp_mode = AsyncMock(side_effect=RuntimeError("rpc timeout"))
        rt = SessionRuntime("agy-err", "/tmp")
        rt.current_mode = "auto"
        await apply_mode(agy_mgr, rt)
        self.assertEqual(rt.current_mode, "full-access")

    def test_format_delegation_prompt_markdown(self):
        md_ro = format_delegation_prompt({
            "title": "只读审查",
            "instruction": "检查 `vibeone/collaboration/engine.py` 的改动。",
            "allowed_paths": [],
            "acceptance_criteria": [],
        })
        self.assertIn("## 委派任务：只读审查", md_ro)
        self.assertIn("### 任务说明\n检查 `vibeone/collaboration/engine.py` 的改动。", md_ro)
        self.assertIn("### 允许修改路径\n- 无（仅允许只读分析）", md_ro)
        self.assertNotIn("### 验收标准", md_ro)
        self.assertNotIn('{"title":', md_ro)

        md_rw = format_delegation_prompt({
            "title": "修复权限",
            "instruction": "将默认模式改为 full-access",
            "allowed_paths": ["vibeone/collaboration/engine.py", "tests/test_collaboration_engine.py"],
            "acceptance_criteria": ["单测通过", "不修改全局默认模式"],
        })
        self.assertIn("- `vibeone/collaboration/engine.py`", md_rw)
        self.assertIn("- `tests/test_collaboration_engine.py`", md_rw)
        self.assertIn("### 验收标准\n- 单测通过\n- 不修改全局默认模式", md_rw)
