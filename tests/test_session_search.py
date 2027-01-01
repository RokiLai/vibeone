import os
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

import server  # noqa: E402
from vibeone import AgyACPManager, CodexAppServerManager, SessionStore  # noqa: E402


class SessionSearchRemovalTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dir_a = self.root / "proj_alpha"
        self.dir_b = self.root / "proj_beta"
        self.dir_hidden = self.root / "proj_hidden"
        self.dir_a.mkdir()
        self.dir_b.mkdir()
        self.dir_hidden.mkdir()

        self.store = SessionStore(self.root / "search_test.db")

        # Profile A (agy2) sessions
        self.store.upsert_session(
            "s_a_main", str(self.dir_a), "重构侧边栏", updated_at=500.0, touch=True, profile="agy2"
        )
        self.store.upsert_item(
            "s_a_main",
            {"id": "i_a1", "type": "thought", "text": "内部思考提到了 WebPush 证书", "ts": 501.0},
        )
        self.store.upsert_item(
            "s_a_main",
            {"id": "i_a2", "type": "assistant", "text": "已经修复了 WebPush 推送通知逻辑。", "ts": 502.0},
        )
        self.store.upsert_item(
            "s_a_main",
            {"id": "i_a3", "type": "user", "text": "请帮我排查 webpush 推送失败的原因", "ts": 503.0},
        )

        self.store.upsert_session(
            "s_a_tool", str(self.dir_b), "日常排查", updated_at=400.0, touch=True, profile="agy2"
        )
        self.store.upsert_item(
            "s_a_tool",
            {
                "id": "i_t1",
                "type": "tool",
                "toolCallId": "call_xyz_unique",
                "name": "run_command",
                "title": "pytest",
                "kind": "execute",
                "status": "completed",
                "args": {"CommandLine": "pytest tests/test_quota.py"},
                "output": "FAILED test_quota_refresh: AssertionError: expected 200",
                "ts": 401.0,
            },
        )

        self.store.upsert_session(
            "s_a_archived", str(self.dir_a), "旧归档会话", updated_at=300.0, touch=True, profile="agy2"
        )
        self.store.upsert_item(
            "s_a_archived",
            {"id": "i_arc1", "type": "assistant", "text": "归档记录里包含 秘密归档关键词", "ts": 301.0},
        )

        self.store.upsert_session(
            "s_a_hidden_sess", str(self.dir_a), "被隐藏的会话", updated_at=200.0, touch=True, profile="agy2"
        )
        self.store.upsert_item(
            "s_a_hidden_sess",
            {"id": "i_hid1", "type": "user", "text": "隐藏会话里的 webpush 内容", "ts": 201.0},
        )

        self.store.upsert_session(
            "s_a_hidden_dir", str(self.dir_hidden), "隐藏目录会话", updated_at=150.0, touch=True, profile="agy2"
        )
        self.store.upsert_item(
            "s_a_hidden_dir",
            {"id": "i_hdir1", "type": "user", "text": "隐藏目录里的 webpush 内容", "ts": 151.0},
        )

        # Profile B (codex) sessions — MUST NEVER leak into agy2 search
        self.store.upsert_session(
            "s_b_codex", str(self.dir_a), "Codex WebPush 专属任务", updated_at=900.0, touch=True, profile="codex"
        )
        self.store.upsert_item(
            "s_b_codex",
            {"id": "i_b1", "type": "user", "text": "这是 codex 账号的 webpush 和 秘密归档关键词", "ts": 901.0},
        )

        # Profile C (agy) sessions — MUST NEVER leak into agy2 or codex search
        self.store.upsert_session(
            "s_c_other", str(self.dir_a), "另一个账号", updated_at=950.0, touch=True, profile="agy"
        )
        self.store.upsert_item(
            "s_c_other",
            {"id": "i_c1", "type": "assistant", "text": "跨账号敏感内容 webpush token_secret_999", "ts": 951.0},
        )

        self.mgr_agy2 = AgyACPManager(str(self.dir_a), self.store, profile="agy2")
        self.mgr_agy2.session_id = "s_a_main"
        self.mgr_agy2._add_archived_sessions({"s_a_archived"})
        self.mgr_agy2._add_hidden_sessions({"s_a_hidden_sess"})
        self.store.set_meta("hidden_workdirs", [str(self.dir_hidden)])

        self.mgr_codex = CodexAppServerManager(str(self.dir_a), self.store, profile="codex")
        self.mgr_codex.session_id = "s_b_codex"

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    async def test_search_endpoint_and_entry_points_retired(self):
        self.assertNotIn("/api/sessions/search", {route.path for route in server.app.routes})
        self.assertFalse(hasattr(server, "search_sessions_api"))
        self.assertFalse(hasattr(self.store, "search_sessions"))
        for mgr in (self.mgr_agy2, self.mgr_codex):
            self.assertFalse(hasattr(mgr, "search_sessions"))
        root = Path(__file__).resolve().parents[1]
        for path in ("index.html", "templates/modals-settings.html"):
            html = (root / path).read_text()
            self.assertNotIn('id="sidebar-search"', html)
            self.assertNotIn('id="archived-search"', html)
        for path in (root / "static").glob("app*.js"):
            self.assertNotIn("/api/sessions/search", path.read_text(), path.name)

    async def test_profiles_keep_distinct_history_without_index(self):
        for profile, ids in (("agy", {"s_c_other"}), ("codex", {"s_b_codex"}),
                             ("agy2", {"s_a_main", "s_a_archived", "s_a_tool",
                                       "s_a_hidden_dir", "s_a_hidden_sess"})):
            self.assertEqual({r["session_id"] for r in self.store.list_sessions(profile=profile)}, ids)
        self.assertEqual([i["type"] for i in self.store.load_items("s_a_main")],
                         ["thought", "assistant", "user"])

    async def test_tool_detail_and_updates_remain_lossless(self):
        item = self.store.get_item("i_t1")
        self.assertEqual(item["args"], {"CommandLine": "pytest tests/test_quota.py"})
        self.assertIn("AssertionError", item["output"])
        item["output"] += "x" * 5000 + "末尾"
        self.store.upsert_item("s_a_tool", item)
        self.assertEqual(self.store.load_items("s_a_tool"), [item])
        item["id"] = "replacement"
        self.store.replace_session_items("s_a_tool", [item])
        self.assertIsNone(self.store.get_item("i_t1"))
        self.assertEqual(self.store.load_items("s_a_tool"), [item])
        self.store.clear_session("s_a_tool")
        self.assertIsNone(self.store.get_item("replacement"))
        self.assertEqual(len(self.store.load_items("s_a_main")), 3)
        self.assertFalse(self.store._conn.execute(
            "SELECT name FROM sqlite_master WHERE name GLOB 'items_fts*'"
        ).fetchall())

    async def test_retire_orphan_version_without_recreating_index(self):
        self.store.set_meta("fts5_items_version", 1)
        with closing(SessionStore(self.store.db_path)._conn) as db:
            self.assertIsNone(db.execute("SELECT value FROM meta WHERE key='fts5_items_version'").fetchone())
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='items_fts'").fetchone())

    async def test_busy_compaction_keeps_history_readable(self):
        import sqlite3
        from unittest.mock import patch

        class BusyVacuum(sqlite3.Connection):
            def execute(self, sql, *args):
                if sql == "VACUUM":
                    raise sqlite3.OperationalError("busy")
                return super().execute(sql, *args)

        self.store._conn.execute("CREATE VIRTUAL TABLE items_fts USING fts5(content)")
        connect = sqlite3.connect
        with patch("vibeone.store.sqlite3.connect", lambda *a, **kw: connect(*a, factory=BusyVacuum, **kw)):
            reopened = SessionStore(self.store.db_path)
        self.addCleanup(reopened._conn.close)
        self.assertEqual(reopened.load_items("s_a_tool"), self.store.load_items("s_a_tool"))
        self.assertFalse(reopened._conn.execute("SELECT name FROM sqlite_master WHERE name='items_fts'").fetchall())

    async def test_streaming_deferred_upsert_coalesces_and_flushes(self) -> None:
        import asyncio

        upsert_calls = []
        orig_upsert_items = self.store.upsert_items

        def _spy_upsert_items(entries):
            upsert_calls.append(len(entries))
            return orig_upsert_items(entries)

        self.store.upsert_items = _spy_upsert_items
        self.mgr_agy2._dirty_flush_interval = 0.05
        sid = "s_a_main"
        item = {"id": "asst_stream_1", "type": "assistant", "text": "part1", "ts": 600.0}
        self.mgr_agy2._add_or_update_item(item, sid=sid, deferred=True)
        item["text"] += " part2_unique_stream"
        self.mgr_agy2._add_or_update_item(item, sid=sid, deferred=True)
        item["text"] += " part3"
        self.mgr_agy2._add_or_update_item(item, sid=sid, deferred=True)

        # In-memory state is updated immediately; DB write is deferred
        self.assertEqual(upsert_calls, [])
        self.assertEqual(
            self.mgr_agy2._runtimes[sid].items_by_id["asst_stream_1"]["text"],
            "part1 part2_unique_stream part3",
        )

        # Wait for scheduled timer flush
        await asyncio.sleep(0.1)
        self.assertEqual(upsert_calls, [1])
        saved = self.store.get_item("asst_stream_1")
        self.assertIsNotNone(saved)
        self.assertEqual(saved["text"], "part1 part2_unique_stream part3")
        self.assertEqual(self.store.load_items(sid)[-1], saved)

    async def test_server_import_uses_isolated_test_db_path(self) -> None:
        from vibeone import config

        self.assertNotEqual(
            Path(server.store.db_path).resolve(),
            (config.BASE_DIR / "vibeone.db").resolve(),
        )


if __name__ == "__main__":
    unittest.main()
