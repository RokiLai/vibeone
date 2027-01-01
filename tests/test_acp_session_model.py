import os
import pathlib
import tempfile
import unittest
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

from vibeone import AgyACPManager, CodexAppServerManager, SessionStore  # noqa: E402


class SessionModelTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self.store = SessionStore(self.root / "test.db")
        self.mgr = AgyACPManager(str(self.root), self.store)
        self.mgr.connected = True
        self.mgr.start = AsyncMock()
        self.mgr.broadcast = AsyncMock()
        self.mgr.broadcast_status = AsyncMock()
        self.mgr._send_request = AsyncMock(return_value={})
        self.mgr.available_models = [{"modelId": "m1"}, {"modelId": "m2"}]

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    async def test_set_model_is_remembered_per_session_and_as_default(self) -> None:
        self.mgr._get_or_create_runtime("old", workdir=str(self.root), title="Old")
        self.mgr.session_id = "old"
        await self.mgr.set_model("m1", sid="old")
        await self.mgr.set_model("m2", sid="other")
        self.assertEqual(self.mgr._get_session_model("old"), "m1")
        self.assertEqual(self.mgr._get_session_model("other"), "m2")
        self.assertEqual(self.mgr._get_preferred_model(), "m2")

    async def test_existing_session_keeps_its_model_on_switch(self) -> None:
        rt = self.mgr._get_or_create_runtime("old", workdir=str(self.root), title="Old")
        rt.current_model = "m1"
        self.mgr._set_session_model("old", "m1")
        self.mgr._set_preferred_model("m2")
        await self.mgr._apply_preferred_model(rt=rt)
        self.mgr._send_request.assert_not_awaited()
        self.assertEqual(rt.current_model, "m1")

    async def test_existing_session_restores_saved_model(self) -> None:
        rt = self.mgr._get_or_create_runtime("old", workdir=str(self.root), title="Old")
        rt.current_model = "m2"
        self.mgr._set_session_model("old", "m1")
        await self.mgr._apply_preferred_model(rt=rt)
        self.assertEqual(rt.current_model, "m1")

    async def test_new_session_uses_latest_default_and_records_it(self) -> None:
        rt = self.mgr._get_or_create_runtime("new", workdir=str(self.root), title="New")
        rt.current_model = "m1"
        self.mgr._set_preferred_model("m2")
        await self.mgr._apply_preferred_model(rt=rt, new_session=True)
        self.assertEqual(rt.current_model, "m2")
        self.assertEqual(self.mgr._get_session_model("new"), "m2")

    async def test_session_without_saved_model_is_untouched(self) -> None:
        rt = self.mgr._get_or_create_runtime("legacy", workdir=str(self.root), title="L")
        rt.current_model = "m1"
        self.mgr._set_preferred_model("m2")
        await self.mgr._apply_preferred_model(rt=rt)
        self.mgr._send_request.assert_not_awaited()
        self.assertEqual(rt.current_model, "m1")


class CodexSessionModelTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self.store = SessionStore(self.root / "test.db")
        self.codex = CodexAppServerManager(str(self.root), self.store, profile="codex")
        self.codex.connected = True
        self.codex.start = AsyncMock()
        self.codex.broadcast = AsyncMock()
        self.codex.broadcast_status = AsyncMock()
        self.codex._send_request = AsyncMock(return_value={})
        self.codex.available_models = [
            {"modelId": "gpt-5.4::medium", "name": "GPT-5.4 (medium)"},
            {"modelId": "gpt-5.4::xhigh", "name": "GPT-5.4 (xhigh)"},
            {"modelId": "gpt-5.3-codex::high", "name": "GPT-5.3 Codex (high)"},
        ]

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    async def test_codex_set_model_remembered_per_thread_and_default(self) -> None:
        self.codex._get_or_create_runtime("t1", workdir=str(self.root))
        self.codex._get_or_create_runtime("t2", workdir=str(self.root))
        await self.codex.set_model("gpt-5.4::medium", sid="t1")
        await self.codex.set_model("gpt-5.4::xhigh", sid="t2")
        self.assertEqual(self.codex._get_session_model("t1"), "gpt-5.4::medium")
        self.assertEqual(self.codex._get_session_model("t2"), "gpt-5.4::xhigh")
        self.assertEqual(self.codex._get_preferred_model(), "gpt-5.4::xhigh")

    async def test_codex_existing_thread_keeps_model_and_new_thread_uses_default(self) -> None:
        self.codex._set_preferred_model("gpt-5.4::xhigh")
        # Legacy thread without saved model keeps model returned by thread/resume
        legacy_rt = self.codex._get_or_create_runtime("t_legacy", workdir=str(self.root))
        self.codex._apply_codex_session_meta(
            {"model": "gpt-5.3-codex", "reasoningEffort": "high"},
            rt=legacy_rt,
        )
        self.assertEqual(legacy_rt.current_model, "gpt-5.3-codex::high")

        # Saved thread restores its own model even if response reports another
        self.codex._set_session_model("t_saved", "gpt-5.4::medium")
        saved_rt = self.codex._get_or_create_runtime("t_saved", workdir=str(self.root))
        self.codex._apply_codex_session_meta(
            {"model": "gpt-5.3-codex", "reasoningEffort": "high"},
            rt=saved_rt,
        )
        self.assertEqual(saved_rt.current_model, "gpt-5.4::medium")

        # New thread uses latest profile default and records it
        new_rt = self.codex._get_or_create_runtime("t_new", workdir=str(self.root))
        self.codex._apply_codex_session_meta(
            {"model": "gpt-5.3-codex", "reasoningEffort": "high"},
            rt=new_rt,
            new_session=True,
        )
        self.assertEqual(new_rt.current_model, "gpt-5.4::xhigh")
        self.assertEqual(self.codex._get_session_model("t_new"), "gpt-5.4::xhigh")

    async def test_codex_resume_omits_global_default_and_uses_session_model(self) -> None:
        self.codex._set_preferred_model("gpt-5.4::xhigh")
        self.codex._send_request = AsyncMock(return_value={"thread": {"id": "t_old", "turns": []}})
        await self.codex._load_or_resume_session("t_old", str(self.root))
        _, params = self.codex._send_request.await_args.args[:2]
        self.assertNotIn("model", params)

        self.codex._set_session_model("t_old", "gpt-5.3-codex::high")
        self.codex._send_request.reset_mock()
        await self.codex._load_or_resume_session("t_old", str(self.root))
        _, params = self.codex._send_request.await_args.args[:2]
        self.assertEqual(params.get("model"), "gpt-5.3-codex")


if __name__ == "__main__":
    unittest.main()
