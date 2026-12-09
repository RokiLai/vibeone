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
        self.assertNotIn("Read auth.py", md)
        self.assertNotIn("工具调用", md)
        self.assertIn("当前分支：`dev`", md)
        self.assertIn("Continue with Codex for verification", md)
        self.assertIn("Latest request: fix lint", md)
        self.assertIn("Lint fixed in server.py", md)
        self.assertIn("### 早期对话概要", md)
        self.assertTrue(res["truncated"])

    def test_completed_turns_keep_only_final_reply_and_drop_tools_and_commentary(self) -> None:
        items = [
            {"id": "u1", "type": "user", "text": "查一下接口超时原因"},
            {"id": "th1", "type": "thought", "text": "hidden thinking step"},
            {"id": "a1_mid1", "type": "assistant", "text": "我先检查一下网关配置。"},
            {"id": "tl1", "type": "tool", "name": "read_file", "title": "Read gateway.py", "status": "completed"},
            {"id": "a1_mid2", "type": "assistant", "text": "正在进一步比对超时阈值。"},
            {"id": "tl2", "type": "tool", "name": "grep", "title": "Search timeout", "status": "completed"},
            {"id": "a1_marker", "type": "assistant", "text": '::browser-complete{title="Checked"}'},
            {"id": "a1_final", "type": "assistant", "text": "已确认是 upstream_timeout 设成了 2s。"},
            {"id": "u2", "type": "user", "text": "画个架构图并说明"},
            {"id": "tl3", "type": "tool", "name": "script", "title": "Run render.py", "status": "completed"},
            {"id": "a2_img", "type": "assistant", "kind": "image_generation", "text": "", "images": [{"url": "/uploads/arch.png"}]},
            {"id": "a2_final", "type": "assistant", "text": "架构图已生成，包含网关和重试队列。"},
        ]
        md = build_handoff_context(
            items,
            source_profile="codex",
            source_session_id="sess_clean_1",
            source_title="Timeout Check",
            workdir="/tmp/proj",
            git_context="",
        )["summary_markdown"]
        self.assertIn("查一下接口超时原因", md)
        self.assertIn("已确认是 upstream_timeout 设成了 2s。", md)
        self.assertIn("画个架构图并说明", md)
        self.assertIn("[生成 1 张图片]", md)
        self.assertIn("架构图已生成，包含网关和重试队列。", md)
        for noise in ("hidden thinking step", "我先检查一下网关配置", "正在进一步比对超时阈值", "::browser-complete", "Read gateway.py", "Run render.py", "[工具:"):
            self.assertNotIn(noise, md)

    def test_interrupted_last_turn_includes_concise_breakpoint_fallback(self) -> None:
        items_a = [
            {"id": "u1", "type": "user", "text": "第一轮任务"},
            {"id": "tl_old", "type": "tool", "name": "bash", "title": "Run old_tool", "status": "completed"},
            {"id": "a1", "type": "assistant", "text": "第一轮已完成"},
            {"id": "u2", "type": "user", "text": "继续修单测"},
            {"id": "a2_prog", "type": "assistant", "text": "正在跑鉴权单测"},
            {"id": "tl_ok", "type": "tool", "name": "bash", "title": "pytest ok_part", "status": "completed"},
            {"id": "tl_fail", "type": "tool", "name": "bash", "title": "pytest auth_test", "status": "failed"},
            {"id": "er2", "type": "error", "text": "401 Unauthorized"},
        ]
        md_a = build_handoff_context(
            items_a, source_profile="agy1", source_session_id="s_err", source_title="Retry", workdir="/tmp/proj", git_context=""
        )["summary_markdown"]
        self.assertNotIn("old_tool", md_a)
        self.assertIn("正在跑鉴权单测", md_a)
        self.assertIn("未生成最终回复", md_a)
        self.assertIn("[工具:failed] pytest auth_test", md_a)
        self.assertIn("[中断原因] 401 Unauthorized", md_a)
        self.assertNotIn("pytest ok_part", md_a)

        items_b = [{"id": "u1", "type": "user", "text": "跑全量排查"}] + [
            {"id": f"tl{i}", "type": "tool", "name": "bash", "title": f"t{i}", "status": "completed"}
            for i in range(1, 6)
        ] + [{"id": "e1", "type": "error", "kind": "early_stop", "text": "模型上游响应异常中止"}]
        md_b = build_handoff_context(
            items_b, source_profile="agy1", source_session_id="s_es", source_title="EarlyStop", workdir="/tmp/proj", git_context=""
        )["summary_markdown"]
        for kept in ("t3", "t4", "t5", "模型上游响应异常中止"):
            self.assertIn(kept, md_b)
        self.assertNotIn("t1", md_b)
        self.assertNotIn("t2", md_b)

        items_c = [
            {"id": "u1", "type": "user", "text": "先看下日志"},
            {"id": "tl_early", "type": "tool", "name": "bash", "title": "tail_early_log", "status": "failed"},
            {"id": "e_early", "type": "error", "text": "transient error"},
            {"id": "u2", "type": "user", "text": "忽略上次错误继续"},
            {"id": "a2", "type": "assistant", "text": "已恢复并完成"},
        ]
        md_c = build_handoff_context(
            items_c, source_profile="agy1", source_session_id="s_rec", source_title="Recovered", workdir="/tmp/proj", git_context=""
        )["summary_markdown"]
        self.assertNotIn("tail_early_log", md_c)
        self.assertNotIn("transient error", md_c)
        self.assertIn("该轮未生成最终回复", md_c)
        self.assertIn("已恢复并完成", md_c)

    def test_earlier_turn_summary_uses_final_reply_without_tool_counts(self) -> None:
        items = [
            {"id": "u1", "type": "user", "text": "分析首轮问题"},
            {"id": "a1_mid", "type": "assistant", "text": "中间播报：先看看日志"},
            {"id": "tl1", "type": "tool", "name": "bash", "title": "cat app.log", "status": "completed"},
            {"id": "a1_fin", "type": "assistant", "text": "首轮最终结论：数据库连接池耗尽"},
            {"id": "u2", "type": "user", "text": "第二轮详细方案 " + ("x" * 900)},
            {"id": "a2", "type": "assistant", "text": "第二轮完整答复 " + ("y" * 900)},
        ]
        md = build_handoff_context(
            items, source_profile="agy1", source_session_id="s_sum", source_title="Brief", workdir="/tmp/proj", max_chars=1600, git_context=""
        )["summary_markdown"]
        self.assertIn("### 早期对话概要", md)
        self.assertIn("首轮最终结论：数据库连接池耗尽", md)
        self.assertNotIn("中间播报", md)
        self.assertNotIn("工具调用", md)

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
