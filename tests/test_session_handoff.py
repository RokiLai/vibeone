import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-handoff-token")

from vibeone.engines.acp import AgyACPManager  # noqa: E402
from vibeone.engines.codex import CodexAppServerManager  # noqa: E402
from vibeone.handoff import (  # noqa: E402
    build_handoff_context,
    execute_session_handoff,
    get_pending_handoff,
    preview_session_handoff,
    strip_handoff_wrapper,
    wrap_prompt_with_handoff,
)
from vibeone.routes.static_assets import render_index_html  # noqa: E402
from vibeone.store import SessionStore  # noqa: E402


class _FakePool:
    def __init__(self, store: SessionStore, managers: dict):
        self.store = store
        self._managers = managers

    def get_manager(self, profile=None):
        key = str(profile or "").strip() or "agy1"
        if key not in self._managers:
            raise ValueError(f"Unknown profile: {key}")
        return self._managers[key]

    async def ensure_profile_ready(self, profile: str):
        return self.get_manager(profile), True


def _make_fake_acp(store: SessionStore, profile: str, workdir: str) -> AgyACPManager:
    mgr = AgyACPManager(workdir, store, profile=profile)
    mgr.connected = True
    mgr.broadcast = AsyncMock()
    mgr._counter = 0

    async def _start():
        mgr.connected = True

    async def _create_new(clear_history: bool = True, workdir=None, *, allow_recovery: bool = True):
        mgr._counter += 1
        if workdir:
            mgr.workdir = workdir
        sid = f"{profile}_sess_{mgr._counter}"
        mgr.session_id = sid
        rt = mgr._get_or_create_runtime(sid, workdir=mgr.workdir, title="新会话")
        rt.loaded_in_acp = True
        if clear_history:
            rt.items = []
            rt.items_by_id = {}
            mgr._mark_session_empty(sid)
        store.upsert_session(sid, mgr.workdir, rt.title, touch=False, profile=profile)

    mgr.start = _start
    mgr._create_new_session = _create_new
    mgr._close_background_session = AsyncMock()
    mgr._close_session_bg = AsyncMock()
    mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])
    return mgr


def _make_fake_codex(store: SessionStore, profile: str, workdir: str) -> CodexAppServerManager:
    mgr = CodexAppServerManager(workdir, store, profile=profile)
    mgr.connected = True
    mgr.broadcast = AsyncMock()
    mgr._counter = 0

    async def _start():
        mgr.connected = True

    async def _create_new(clear_history: bool = True, workdir=None, *, allow_recovery: bool = True):
        mgr._counter += 1
        if workdir:
            mgr.workdir = workdir
        sid = f"thr_new_{mgr._counter}"
        mgr.session_id = sid
        rt = mgr._get_or_create_runtime(sid, workdir=mgr.workdir, title="新会话")
        rt.loaded_in_acp = True
        if clear_history:
            rt.items = []
            rt.items_by_id = {}
            mgr._mark_session_empty(sid)
        store.upsert_session(sid, mgr.workdir, rt.title, touch=False, profile=profile)

    mgr.start = _start
    mgr._create_new_session = _create_new
    mgr._close_background_session = AsyncMock()
    mgr._close_session_bg = AsyncMock()
    mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])
    return mgr


class HandoffUnitTest(unittest.TestCase):
    def test_build_handoff_context_filters_thought_and_compacts_budget(self) -> None:
        items = [
            {"id": "t0", "type": "thought", "text": "internal scratchpad should be excluded"},
            {"id": "u1", "type": "user", "text": "First ask about auth bug " + ("x" * 600)},
            {
                "id": "tl1",
                "type": "tool",
                "name": "read_file",
                "title": "Read auth.py",
                "status": "completed",
                "output": "HUGE OUTPUT " * 200,
            },
            {"id": "a1", "type": "assistant", "text": "Found token expiry issue " + ("y" * 600)},
            {"id": "u2", "type": "user", "text": "Second ask: add unit test " + ("z" * 600)},
            {"id": "a2", "type": "assistant", "text": "Added test_auth.py " + ("w" * 600)},
            {"id": "u3", "type": "user", "text": "Latest request: fix lint"},
            {"id": "a3", "type": "assistant", "text": "Lint fixed in server.py"},
        ]
        res = build_handoff_context(
            items,
            source_profile="agy1",
            source_session_id="sess_src_123456",
            source_title="Auth Refactor",
            workdir="/tmp/proj",
            note="Continue with Codex for verification",
            max_chars=1600,
            git_context="- 当前分支：`dev`",
        )
        md = res["summary_markdown"]
        self.assertEqual(res["turn_count"], 3)
        self.assertNotIn("internal scratchpad", md)
        self.assertNotIn("HUGE OUTPUT", md)
        self.assertIn("当前分支：`dev`", md)
        self.assertIn("Continue with Codex for verification", md)
        self.assertIn("Latest request: fix lint", md)
        self.assertIn("Lint fixed in server.py", md)
        self.assertIn("### 早期对话概要", md)
        self.assertTrue(res["truncated"])

    def test_wrap_and_strip_handoff_for_normal_slash_and_control_prompts(self) -> None:
        entry = {
            "source_profile": "agy1",
            "source_session_id": "sess_abc123456789",
            "workdir": "/tmp/repo",
            "context": "### 交接来源信息\n- 原会话：Demo",
        }
        wrapped, consumed = wrap_prompt_with_handoff("请帮我继续修复单测", entry)
        self.assertTrue(consumed)
        self.assertIn("<vibeone_handoff", wrapped)
        self.assertEqual(strip_handoff_wrapper(wrapped), "请帮我继续修复单测")

        slash_wrapped, slash_consumed = wrap_prompt_with_handoff("/plan fix tests", entry)
        self.assertTrue(slash_consumed)
        self.assertTrue(slash_wrapped.startswith("/plan fix tests\n\n<vibeone_handoff"))
        self.assertEqual(strip_handoff_wrapper(slash_wrapped), "/plan fix tests")

        for ctrl in ("/compact", "/review branch main", "/fork", "/clear"):
            unchanged, ctrl_consumed = wrap_prompt_with_handoff(ctrl, entry)
            self.assertFalse(ctrl_consumed)
            self.assertEqual(unchanged, ctrl)


class HandoffIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.workdir = str(self.root / "repo")
        os.makedirs(self.workdir, exist_ok=True)
        self.store = SessionStore(self.root / "vibeone.db")
        self.agy1 = _make_fake_acp(self.store, "agy1", self.workdir)
        self.codex = _make_fake_codex(self.store, "codex", self.workdir)
        self.pool = _FakePool(self.store, {"agy1": self.agy1, "codex": self.codex})

        self.agy1.session_id = "src_sess_1"
        src_rt = self.agy1._get_or_create_runtime("src_sess_1", workdir=self.workdir, title="排查登录超时")
        self.agy1._add_or_update_item(
            {"id": "u_src_1", "type": "user", "text": "先定位一下超时原因", "images": [], "ts": 100.0},
            sid="src_sess_1",
        )
        self.agy1._add_or_update_item(
            {"id": "t_src_1", "type": "thought", "text": "internal thought", "ts": 101.0},
            sid="src_sess_1",
        )
        self.agy1._add_or_update_item(
            {"id": "a_src_1", "type": "assistant", "text": "已定位在 auth.py 第 42 行", "ts": 102.0},
            sid="src_sess_1",
        )
        self.agy1._flush_pending_items("src_sess_1")
        self.store.upsert_session("src_sess_1", self.workdir, src_rt.title, touch=True, profile="agy1")

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    async def test_preview_execute_lazy_injection_and_replay_strip(self) -> None:
        preview = await preview_session_handoff(
            self.pool,
            source_profile="agy1",
            source_session_id="src_sess_1",
            note="切换到 Codex 补测试",
        )
        self.assertTrue(preview["ok"])
        self.assertIn("已定位在 auth.py 第 42 行", preview["summary_markdown"])
        self.assertIn("切换到 Codex 补测试", preview["summary_markdown"])

        res = await execute_session_handoff(
            self.pool,
            source_profile="agy1",
            source_session_id="src_sess_1",
            target_profile="codex",
            note="切换到 Codex 补测试",
            archive_source=True,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["archived_source"])
        new_sid = res["target_session_id"]
        self.assertEqual(res["title"], "排查登录超时 (交接)")
        self.assertIsNotNone(get_pending_handoff(self.store, new_sid))
        self.assertNotIn(new_sid, self.codex._get_empty_sessions())

        stored_items = self.store.load_items(new_sid)
        self.assertEqual(len(stored_items), 1)
        self.assertEqual(stored_items[0]["type"], "handoff")
        self.assertEqual(stored_items[0]["status"], "pending")

        sent_prompts = []

        async def _fake_run_turn(sid: str, prompt_text: str, images=None):
            sent_prompts.append((sid, prompt_text))
            rt = self.codex._get_or_create_runtime(sid)
            rt.is_busy = False

        self.codex._run_prompt_turn = _fake_run_turn

        # Control slash command must NOT consume pending handoff
        await self.codex.send_prompt("/compact", display_text="/compact", sid=new_sid)
        await asyncio.sleep(0)
        self.assertEqual(sent_prompts[-1][1], "/compact")
        self.assertIsNotNone(get_pending_handoff(self.store, new_sid))

        # First real user prompt consumes pending handoff transparently
        await self.codex.send_prompt("请给 auth.py 补单元测试", display_text="请给 auth.py 补单元测试", sid=new_sid)
        await asyncio.sleep(0)
        self.assertIn("<vibeone_handoff", sent_prompts[-1][1])
        self.assertIn("请给 auth.py 补单元测试", sent_prompts[-1][1])
        self.assertIsNone(get_pending_handoff(self.store, new_sid))

        updated_items = self.store.load_items(new_sid)
        handoff_card = next(it for it in updated_items if it["type"] == "handoff")
        self.assertEqual(handoff_card["status"], "injected")
        user_items = [it for it in updated_items if it["type"] == "user"]
        self.assertEqual(user_items[-1]["text"], "请给 auth.py 补单元测试")

        # Second prompt goes plain
        await self.codex.send_prompt("再运行 pytest", display_text="再运行 pytest", sid=new_sid)
        await asyncio.sleep(0)
        self.assertEqual(sent_prompts[-1][1], "再运行 pytest")

        # Replay stripping works for both Codex and ACP
        codex_ui = CodexAppServerManager._convert_codex_item_to_ui(
            {"id": "m1", "type": "userMessage", "content": [{"type": "text", "text": sent_prompts[1][1]}]}
        )
        self.assertEqual(codex_ui["text"], "请给 auth.py 补单元测试")

        self.agy1._apply_loaded_items(
            "replay_test_sid",
            [{"id": "u_r1", "type": "user", "text": sent_prompts[1][1], "images": [], "ts": 1.0}],
        )
        self.assertEqual(self.store.load_items("replay_test_sid")[0]["text"], "请给 auth.py 补单元测试")

    async def test_same_profile_handoff_creates_distinct_session(self) -> None:
        res = await execute_session_handoff(
            self.pool,
            source_profile="agy1",
            source_session_id="src_sess_1",
            target_profile="agy1",
            note="同账号精简上下文重开",
            archive_source=False,
        )
        self.assertNotEqual(res["target_session_id"], "src_sess_1")
        self.assertIsNotNone(get_pending_handoff(self.store, res["target_session_id"]))


class HandoffFrontendTest(unittest.TestCase):
    def test_index_contains_handoff_modal_and_header_button(self) -> None:
        html = render_index_html()
        self.assertIn('id="handoff-modal"', html)
        self.assertIn('id="btn-header-handoff"', html)

    def test_handoff_card_dom_rendering_via_jsc(self) -> None:
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        root = Path(__file__).resolve().parent.parent
        handoff_js = (root / "static" / "app-handoff.js").read_text(encoding="utf-8")
        harness = f"""
const els = {{ chatList: {{ appendChild() {{}}, addEventListener() {{}}, contains() {{ return false; }} }} }};
const state = {{ profiles: [], currentProfile: 'agy1', currentSessionId: 's1', items: [] }};
const document = {{
  getElementById() {{ return null; }},
  addEventListener() {{}},
  createElement() {{
    return {{
      dataset: {{}},
      className: '',
      _html: '',
      set innerHTML(v) {{ this._html = v; }},
      get innerHTML() {{ return this._html; }},
      querySelector() {{ return null; }},
    }};
  }},
}};
function escapeHtml(s) {{ return String(s || ''); }}
function formatClockTime() {{ return '23:30'; }}
{handoff_js}
const pendingEl = renderHandoffCardDom(null, {{
  id: 'h1',
  type: 'handoff',
  status: 'pending',
  source_profile: 'agy1',
  source_session_id: 'src1',
  source_title: '调试任务',
  workdir: '/tmp/repo',
  note: '请接手',
  turn_count: 4,
  chars: 980,
  text: '### 上下文',
}}, els.chatList);
const injectedEl = renderHandoffCardDom(null, {{
  id: 'h2',
  type: 'handoff',
  status: 'injected',
  source_profile: 'codex',
  source_session_id: 'src2',
  source_title: '测试任务',
  workdir: '/tmp/repo',
  turn_count: 2,
  chars: 420,
  text: '### 上下文2',
}}, els.chatList);
print(JSON.stringify({{ pendingHtml: pendingEl.innerHTML, injectedHtml: injectedEl.innerHTML }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertIn("待注入", out["pendingHtml"])
        self.assertIn("btn-handoff-jump-source", out["pendingHtml"])
        self.assertIn('data-source-profile="agy1"', out["pendingHtml"])
        self.assertIn('data-source-session-id="src1"', out["pendingHtml"])
        self.assertIn("已注入", out["injectedHtml"])


if __name__ == "__main__":
    unittest.main()
