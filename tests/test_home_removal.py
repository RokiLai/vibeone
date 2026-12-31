"""Tests for session/project removal isolation across ACP, Codex, and Muse."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from vibeone import AgyACPManager, CodexAppServerManager, SessionStore, config
from vibeone.engines.acp import SessionRuntime
from vibeone.engines.muse import MuseEngineManager
from vibeone.home_view import VIEW_HOME, VIEW_SESSION
from vibeone.muse_store import MuseStore


class _FakeWS:
    def __init__(self, name: str):
        self.name = name
        self.messages = []

    async def send_text(self, payload: str) -> None:
        self.messages.append(json.loads(payload))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        pass


class HomeRemovalIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dir_a = self.root / "project_a"
        self.dir_b = self.root / "project_b"
        self.dir_a.mkdir()
        self.dir_b.mkdir()
        self.file_a = self.dir_a / "keep.txt"
        self.file_a.write_text("do not delete", encoding="utf-8")

        self.store = SessionStore(self.root / "test.db")
        self.clients = set()
        self.client_visible = {}
        self.client_views = {}

    async def asyncTearDown(self):
        self.store._conn.close()
        self._tmp.cleanup()

    def _wire_ws(self, ws: _FakeWS, profile: str, sid, mode: str = VIEW_SESSION) -> None:
        self.clients.add(ws)
        self.client_visible[ws] = True
        self.client_views[ws] = {
            "profile": profile,
            "session_id": None if mode == VIEW_HOME else sid,
            "mode": mode,
        }

    def _make_acp(self, profile: str = "agy2") -> AgyACPManager:
        mgr = AgyACPManager(
            str(self.dir_a), self.store, profile=profile,
            clients=self.clients, client_visible=self.client_visible, client_views=self.client_views,
        )
        mgr.connected = True
        mgr.start = AsyncMock()
        mgr._send_request = AsyncMock(return_value={})
        return mgr

    def _make_codex(self, profile: str = "codex") -> CodexAppServerManager:
        mgr = CodexAppServerManager(
            str(self.dir_a), self.store, profile=profile,
            clients=self.clients, client_visible=self.client_visible, client_views=self.client_views,
        )
        mgr.connected = True
        mgr.start = AsyncMock()
        mgr._send_request = AsyncMock(return_value={"data": []})
        return mgr

    def _seed(self, mgr, sid: str, cwd: Path, title: str, busy: bool = False) -> SessionRuntime:
        rt = SessionRuntime(sid, str(cwd), title)
        rt.loaded_in_acp = True
        rt.is_busy = busy
        mgr._runtimes[sid] = rt
        self.store.upsert_session(sid, str(cwd), title, profile=mgr.current_profile)
        self.store.upsert_item(sid, {"id": f"u_{sid}", "type": "user", "text": title, "ts": 1.0})
        return rt

    async def test_acp_remove_current_and_non_current_session_no_auto_replacement(self):
        mgr = self._make_acp("agy2")
        self._seed(mgr, "s1", self.dir_a, "S1")
        rt_bg = self._seed(mgr, "s2", self.dir_b, "S2", busy=True)
        self._seed(mgr, "s3", self.dir_a, "S3")
        mgr.session_id = "s1"
        mgr._set_profile_session_id("s1")

        ws_s1 = _FakeWS("s1_tab")
        ws_s2 = _FakeWS("s2_tab")
        ws_s3 = _FakeWS("s3_tab")
        ws_home = _FakeWS("home_tab")
        ws_other_prof = _FakeWS("codex_tab")
        self._wire_ws(ws_s1, "agy2", "s1")
        self._wire_ws(ws_s2, "agy2", "s2")
        self._wire_ws(ws_s3, "agy2", "s3")
        self._wire_ws(ws_home, "agy2", None, mode=VIEW_HOME)
        self._wire_ws(ws_other_prof, "codex", "c1")

        # 1. Remove s3 (NOT engine current, viewed by ws_s3) -> ONLY ws_s3 notified, engine stays on s1
        res3 = await mgr.remove_session("s3")
        self.assertTrue(res3["ok"])
        self.assertFalse(res3["was_current"])
        self.assertEqual(mgr.session_id, "s1")
        self.assertEqual(self.client_views[ws_s3], {"profile": "agy2", "session_id": None, "mode": VIEW_HOME})
        self.assertEqual(ws_s3.messages[0]["type"], "view_state")
        self.assertEqual(ws_s3.messages[0]["data"]["mode"], "home")
        self.assertEqual(ws_s3.messages[0]["data"]["current_profile"], "agy2")
        self.assertEqual(ws_s3.messages[0]["data"]["reason"], "removed")
        self.assertNotIn("session_id", ws_s3.messages[0]["data"])
        self.assertFalse(any(m["type"] == "view_state" for m in ws_s1.messages))
        self.assertFalse(any(m["type"] == "view_state" for m in ws_s2.messages))
        self.assertFalse(any(m["type"] == "view_state" for m in ws_home.messages))
        self.assertEqual(ws_other_prof.messages, [])

        for w in (ws_s1, ws_s2, ws_s3, ws_home):
            w.messages.clear()

        # 2. Remove s1 (engine current) -> NO auto-create, NO auto-switch to s2, background s2 & files preserved
        res1 = await mgr.remove_session("s1")
        self.assertTrue(res1["ok"])
        self.assertTrue(res1["was_current"])
        self.assertIsNone(mgr.session_id)
        self.assertIsNone(res1["current_session_id"])
        self.assertIsNone(mgr._get_profile_session_id())
        self.assertNotIn("session/new", [c.args[0] for c in mgr._send_request.await_args_list if c.args])
        self.assertEqual(self.client_views[ws_s1], {"profile": "agy2", "session_id": None, "mode": VIEW_HOME})
        self.assertEqual(ws_s1.messages[0]["type"], "view_state")
        self.assertEqual(ws_s1.messages[0]["data"]["reason"], "removed")
        self.assertFalse(any(m["type"] == "snapshot" for m in ws_s1.messages))
        # Unaffected tabs & background runtime & disk files preserved
        self.assertEqual(self.client_views[ws_s2]["session_id"], "s2")
        self.assertFalse(any(m["type"] == "view_state" for m in ws_s2.messages))
        self.assertFalse(any(m["type"] == "view_state" for m in ws_home.messages))
        self.assertTrue(rt_bg.is_busy)
        self.assertIn("s2", mgr._runtimes)
        self.assertTrue(self.file_a.is_file())

    async def test_acp_remove_workdir_notifies_only_affected_and_preserves_files_and_bg(self):
        mgr = self._make_acp("agy2")
        self._seed(mgr, "a1", self.dir_a, "A1")
        self._seed(mgr, "a2", self.dir_a, "A2")
        rt_b = self._seed(mgr, "b1", self.dir_b, "B1", busy=True)
        mgr.session_id = "a1"
        mgr._set_profile_session_id("a1")
        mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])

        ws_a1 = _FakeWS("a1")
        ws_a2 = _FakeWS("a2")
        ws_b1 = _FakeWS("b1")
        ws_home = _FakeWS("home")
        self._wire_ws(ws_a1, "agy2", "a1")
        self._wire_ws(ws_a2, "agy2", "a2")
        self._wire_ws(ws_b1, "agy2", "b1")
        self._wire_ws(ws_home, "agy2", None, mode=VIEW_HOME)

        res = await mgr.remove_workdir(str(self.dir_a))
        self.assertTrue(res["ok"])
        self.assertEqual(res["removed_count"], 2)
        self.assertIsNone(mgr.session_id)
        self.assertIsNone(res["current_session_id"])
        self.assertNotIn("session/new", [c.args[0] for c in mgr._send_request.await_args_list if c.args])
        self.assertFalse(mgr._same_dir(mgr.workdir, str(self.dir_a)))

        for w in (ws_a1, ws_a2):
            self.assertEqual(self.client_views[w], {"profile": "agy2", "session_id": None, "mode": VIEW_HOME})
            self.assertEqual(w.messages[0]["type"], "view_state")
            self.assertEqual(w.messages[0]["data"]["reason"], "removed")
        self.assertEqual(self.client_views[ws_b1]["session_id"], "b1")
        self.assertFalse(any(m["type"] == "view_state" for m in ws_b1.messages))
        self.assertFalse(any(m["type"] == "view_state" for m in ws_home.messages))
        self.assertTrue(rt_b.is_busy)
        self.assertTrue(self.file_a.is_file())

    async def test_codex_remove_session_and_workdir_no_auto_replacement(self):
        mgr = self._make_codex("codex")
        self._seed(mgr, "th1", self.dir_a, "TH1")
        rt_bg = self._seed(mgr, "th2", self.dir_b, "TH2", busy=True)
        self._seed(mgr, "th3", self.dir_a, "TH3")
        mgr.session_id = "th1"
        mgr._set_profile_session_id("th1")

        ws_1 = _FakeWS("th1")
        ws_2 = _FakeWS("th2")
        ws_3 = _FakeWS("th3")
        self._wire_ws(ws_1, "codex", "th1")
        self._wire_ws(ws_2, "codex", "th2")
        self._wire_ws(ws_3, "codex", "th3")

        # Remove non-current th3 viewed by ws_3
        await mgr.remove_session("th3")
        self.assertEqual(mgr.session_id, "th1")
        self.assertEqual(self.client_views[ws_3]["mode"], VIEW_HOME)
        self.assertEqual(ws_3.messages[0]["type"], "view_state")
        self.assertFalse(any(m["type"] == "view_state" for m in ws_1.messages))
        ws_1.messages.clear()

        # Remove current th1 -> stays unbound, no thread/start, background th2 kept
        res = await mgr.remove_session("th1")
        self.assertTrue(res["was_current"])
        self.assertIsNone(mgr.session_id)
        self.assertIsNone(mgr._get_profile_session_id())
        self.assertNotIn("thread/start", [c.args[0] for c in mgr._send_request.await_args_list if c.args])
        self.assertEqual(self.client_views[ws_1]["mode"], VIEW_HOME)
        self.assertEqual(ws_1.messages[0]["data"]["reason"], "removed")
        self.assertEqual(self.client_views[ws_2]["session_id"], "th2")
        self.assertTrue(rt_bg.is_busy)

        # Remove workdir project_b -> affects ws_2 only, keeps disk files
        ws_2.messages.clear()
        res_dir = await mgr.remove_workdir(str(self.dir_b))
        self.assertTrue(res_dir["ok"])
        self.assertEqual(self.client_views[ws_2]["mode"], VIEW_HOME)
        self.assertEqual(ws_2.messages[0]["data"]["reason"], "removed")
        self.assertTrue(self.dir_b.is_dir())

    async def test_muse_remove_session_no_auto_replacement_and_home_unread(self):
        muse_store = MuseStore(self.root / "test.db")
        try:
            mgr = MuseEngineManager(
                config.ensure_general_workdir(), self.store,
                clients=self.clients, client_visible=self.client_visible, client_views=self.client_views,
                muse_store=muse_store,
            )
            t1 = await mgr.reset_session(broadcast_all=False)
            t2 = await mgr.reset_session(broadcast_all=False)
            self.assertEqual(mgr.session_id, t2)

            ws_t1 = _FakeWS("m1")
            ws_t2 = _FakeWS("m2")
            ws_home = _FakeWS("m_home")
            self._wire_ws(ws_t1, mgr.current_profile, t1)
            self._wire_ws(ws_t2, mgr.current_profile, t2)
            self._wire_ws(ws_home, mgr.current_profile, None, mode=VIEW_HOME)

            # Home client must NOT count as visible viewer for Muse unread/push
            self.client_visible[ws_t1] = False
            self.assertFalse(mgr._has_visible_viewer(t1))

            # Remove non-current t1 -> ONLY ws_t1 receives view_state(removed)
            res1 = await mgr.remove_session(t1)
            self.assertTrue(res1["ok"])
            self.assertFalse(res1["was_current"])
            self.assertEqual(mgr.session_id, t2)
            self.assertEqual(self.client_views[ws_t1]["mode"], VIEW_HOME)
            self.assertEqual(ws_t1.messages[0]["type"], "view_state")
            self.assertEqual(ws_t1.messages[0]["data"]["reason"], "removed")
            self.assertFalse(any(m["type"] == "view_state" for m in ws_t2.messages))

            # Removed Muse session cannot be silently recreated via switch_session
            with self.assertRaises(ValueError):
                await mgr.switch_session(t1)

            # Remove last/current t2 -> NO auto-create replacement thread!
            ws_t2.messages.clear()
            res2 = await mgr.remove_session(t2)
            self.assertTrue(res2["was_current"])
            self.assertIsNone(mgr.session_id)
            self.assertIsNone(res2["current_session_id"])
            self.assertEqual(self.store.list_sessions(profile=mgr.current_profile), [])
            self.assertEqual(self.client_views[ws_t2]["mode"], VIEW_HOME)
            self.assertEqual(ws_t2.messages[0]["type"], "view_state")
            self.assertEqual(ws_t2.messages[0]["data"]["reason"], "removed")
        finally:
            muse_store.close()

    async def test_delete_profile_notifies_only_affected_clients_with_view_state(self):
        from unittest import mock
        from vibeone.engines.pool import ProfileManagerPool

        iso_dir = self.root / "iso_profiles"
        tmp_prof = iso_dir / "agy_tmp"
        tok = tmp_prof / ".gemini/antigravity-cli/antigravity-oauth-token"
        tok.parent.mkdir(parents=True)
        tok.write_text(json.dumps({"token": {"access_token": "t"}, "id_token_email": "x@e.com"}), encoding="utf-8")
        codex_dir = self.root / "codex_profiles"
        codex_dir.mkdir()

        with mock.patch.object(config, "AGY_PROFILES_DIR", iso_dir), \
             mock.patch.object(config, "CODEX_PROFILES_DIR", codex_dir), \
             mock.patch.object(config, "REAL_HOME", self.root):
            pool = ProfileManagerPool(str(self.dir_a), self.store)
            pool.current_profile = "agy"
            ws_del = _FakeWS("del_prof_tab")
            ws_keep = _FakeWS("keep_prof_tab")
            pool.clients.update({ws_del, ws_keep})
            pool.set_client_view(ws_del, "agy_tmp", "s_tmp")
            pool.set_client_view(ws_keep, "agy", "s_keep")

            res = await pool.delete_profile("agy_tmp", force=True)
            self.assertTrue(res["ok"])
            self.assertTrue(pool.is_client_home(ws_del))
            self.assertEqual(pool.get_client_view(ws_del), ("agy", None))
            self.assertEqual(pool.get_client_view(ws_keep), ("agy", "s_keep"))
            self.assertEqual(ws_del.messages[0]["type"], "view_state")
            self.assertEqual(ws_del.messages[0]["data"]["mode"], "home")
            self.assertEqual(ws_del.messages[0]["data"]["current_profile"], "agy")
            self.assertEqual(ws_del.messages[0]["data"]["reason"], "removed")
            self.assertNotIn("session_id", ws_del.messages[0]["data"])
            self.assertEqual(ws_keep.messages, [])

    async def test_per_client_archive_sessions_notifies_affected_without_auto_replacement(self):
        mgr = self._make_acp("agy2")
        self._seed(mgr, "a1", self.dir_a, "A1")
        rt_bg = self._seed(mgr, "a2", self.dir_a, "A2", busy=True)
        self._seed(mgr, "a3", self.dir_b, "A3")
        mgr.session_id = "a1"
        mgr._set_profile_session_id("a1")

        ws_a1 = _FakeWS("a1")
        ws_a2 = _FakeWS("a2")
        ws_a3 = _FakeWS("a3")
        ws_home = _FakeWS("home")
        self._wire_ws(ws_a1, "agy2", "a1")
        self._wire_ws(ws_a2, "agy2", "a2")
        self._wire_ws(ws_a3, "agy2", "a3")
        self._wire_ws(ws_home, "agy2", None, mode=VIEW_HOME)

        # Archive non-current a3 -> ONLY ws_a3 receives view_state(removed), engine stays on a1
        res3 = await mgr.archive_sessions(["a3"])
        self.assertTrue(res3["ok"])
        self.assertEqual(mgr.session_id, "a1")
        self.assertEqual(self.client_views[ws_a3]["mode"], VIEW_HOME)
        self.assertEqual(ws_a3.messages[0]["type"], "view_state")
        self.assertEqual(ws_a3.messages[0]["data"]["reason"], "removed")
        self.assertFalse(any(m["type"] == "snapshot" for m in ws_a3.messages))
        self.assertFalse(any(m["type"] == "view_state" for m in ws_a1.messages))
        ws_a1.messages.clear()

        # Archive current a1 -> NO auto-create, NO fallback snapshot, ONLY ws_a1 notified
        res1 = await mgr.archive_sessions(["a1"])
        self.assertTrue(res1["was_current"])
        self.assertIsNone(mgr.session_id)
        self.assertIsNone(res1["current_session_id"])
        self.assertNotIn("session/new", [c.args[0] for c in mgr._send_request.await_args_list if c.args])
        self.assertEqual(self.client_views[ws_a1]["mode"], VIEW_HOME)
        self.assertEqual(ws_a1.messages[0]["type"], "view_state")
        self.assertEqual(ws_a1.messages[0]["data"]["reason"], "removed")
        self.assertFalse(any(m["type"] == "snapshot" for m in ws_a1.messages))
        self.assertEqual(self.client_views[ws_a2]["session_id"], "a2")
        self.assertTrue(rt_bg.is_busy)

    async def test_standalone_remove_workdir_switches_only_existing_and_never_auto_creates(self):
        mgr = AgyACPManager(str(self.dir_a), self.store, profile="agy2")
        mgr.connected = True
        mgr.start = AsyncMock()
        mgr._send_request = AsyncMock(return_value={"sessionId": "b1"})
        mgr._fetch_cached_acp_sessions = AsyncMock(return_value=[])
        mgr.broadcast = AsyncMock()
        self._seed(mgr, "a1", self.dir_a, "A1")
        self._seed(mgr, "b1", self.dir_b, "B1")
        mgr.session_id = "a1"

        # 1. Standalone with another existing directory -> preserves legacy switch to b1
        res1 = await mgr.remove_workdir(str(self.dir_a))
        self.assertTrue(res1["ok"])
        self.assertEqual(mgr.session_id, "b1")
        self.assertTrue(mgr._same_dir(mgr.workdir, str(self.dir_b)))

        # 2. Standalone with NO other existing directory left -> NEVER auto-creates!
        mgr._send_request.reset_mock()
        res2 = await mgr.remove_workdir(str(self.dir_b))
        self.assertTrue(res2["ok"])
        self.assertIsNone(mgr.session_id)
        self.assertNotIn("session/new", [c.args[0] for c in mgr._send_request.await_args_list if c.args])
        sent_types = [c.args[0]["type"] for c in mgr.broadcast.await_args_list if c.args]
        self.assertIn("view_state", sent_types)


if __name__ == "__main__":
    unittest.main()
