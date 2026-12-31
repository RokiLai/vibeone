"""Tests for unbound Home view protocol, WS actions, broadcast isolation, and view_seq."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import WebSocketDisconnect
from starlette.websockets import WebSocketState

from vibeone.engines.acp import AgyACPManager, SessionRuntime
from vibeone.engines.pool import ProfileManagerPool
from vibeone.home_view import VIEW_HOME, VIEW_SESSION, get_ws_view
from vibeone.routes.sessions import build_sessions_router
from vibeone.routes.ws import build_ws_router
from vibeone.store import SessionStore


class _FakeEndpointWS:
    def __init__(self, query_params=None):
        self.query_params = query_params or {}
        self.client_state = WebSocketState.CONNECTED
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.sent = []

    async def accept(self):
        pass

    async def close(self, code: int = 1000, reason: str = ""):
        self.client_state = WebSocketState.DISCONNECTED

    async def receive_text(self) -> str:
        item = await self.incoming.get()
        if isinstance(item, BaseException):
            raise item
        return item

    async def send_text(self, payload: str) -> None:
        self.sent.append(json.loads(payload))


class _TestPool:
    def __init__(self, managers, active_profile: str, store: SessionStore):
        self._managers = dict(managers)
        self.store = store
        self.active = self._managers[active_profile]
        self.current_profile = active_profile
        self.clients = set()
        self._client_visible = {}
        self._client_views = {}
        self.fail_profiles = {}
        self.ready_gate = None
        self.ready_started = asyncio.Event()

    def get_manager(self, profile=None):
        if not profile:
            return self.active
        return self._managers[profile]

    async def ensure_profile_ready(self, profile: str):
        if profile in self.fail_profiles:
            raise self.fail_profiles[profile]
        if self.ready_gate is not None and profile != self.active.current_profile:
            self.ready_started.set()
            await self.ready_gate.wait()
        if profile not in self._managers:
            raise ValueError(f"未找到账号配置: {profile}")
        return self._managers[profile], True

    def set_client_view(self, ws, profile: str, session_id, *, mode=None):
        eff_mode = VIEW_HOME if mode == VIEW_HOME else VIEW_SESSION
        self._client_views[ws] = {
            "profile": profile,
            "session_id": None if eff_mode == VIEW_HOME else session_id,
            "mode": eff_mode,
        }

    def get_client_view(self, ws):
        v = self._client_views.get(ws)
        if v and v.get("profile"):
            return v["profile"], (None if v.get("mode") == VIEW_HOME else v.get("session_id"))
        return self.current_profile, self.active.session_id

    async def send_ws_text(self, ws, payload: str) -> bool:
        if ws.client_state != WebSocketState.CONNECTED:
            return False
        ws.sent.append(json.loads(payload))
        return True

    def remove_client(self, ws):
        self.clients.discard(ws)
        self._client_visible.pop(ws, None)
        self._client_views.pop(ws, None)


class HomeViewProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dir_a = self.root / "proj_a"
        self.dir_a.mkdir()
        self.store = SessionStore(self.root / "test.db")
        self.clients = set()
        self.client_visible = {}
        self.client_views = {}

        self.agy = self._make_mgr("agy", "s_agy_1")
        self.codex = self._make_mgr("codex", "s_codex_1")
        self.pool = _TestPool({"agy": self.agy, "codex": self.codex}, "agy", self.store)
        self.pool.clients = self.clients
        self.pool._client_visible = self.client_visible
        self.pool._client_views = self.client_views

        _, handlers = build_ws_router(lambda: self.pool, lambda _w: True, lambda _w: True)
        self.ws_endpoint = handlers["websocket_endpoint"]

    async def asyncTearDown(self):
        self.store._conn.close()
        self._tmp.cleanup()

    def _make_mgr(self, profile: str, sid: str) -> AgyACPManager:
        mgr = AgyACPManager(
            str(self.dir_a), self.store, profile=profile,
            clients=self.clients, client_visible=self.client_visible, client_views=self.client_views,
        )
        mgr.connected = True
        mgr.session_id = sid
        rt = SessionRuntime(sid, str(self.dir_a), f"{profile}:{sid}")
        rt.loaded_in_acp = True
        mgr._runtimes[sid] = rt
        self.store.upsert_session(sid, str(self.dir_a), rt.title, profile=profile)
        self.store.upsert_item(sid, {"id": f"u_{sid}", "type": "user", "text": "hello", "ts": 1.0})

        async def _send_ws(ws_obj, payload: str) -> bool:
            return await self.pool.send_ws_text(ws_obj, payload)

        mgr.send_ws_text = _send_ws
        mgr.start = AsyncMock()
        return mgr

    async def _close_ws(self, ws: _FakeEndpointWS, task: asyncio.Task) -> None:
        await ws.incoming.put(WebSocketDisconnect(code=1000))
        await asyncio.wait_for(task, timeout=1.0)

    async def test_ws_view_home_stays_unbound_and_blocks_session_actions(self):
        self.agy._runtimes["s_agy_1"].is_busy = True
        self.agy._runtimes["s_agy_1"].pending_permissions["p1"] = {"key": "p1"}
        self.agy.increment_unread("s_agy_1")
        self.agy.send_prompt = AsyncMock()
        self.agy.cancel_current_turn = AsyncMock()
        self.agy.set_mode = AsyncMock()
        self.agy.set_model = AsyncMock()
        self.agy.remove_queued_prompt = AsyncMock()
        self.agy.clear_queued_prompts = AsyncMock()
        self.agy.run_next_queued_prompt = AsyncMock()
        self.agy.steer_queued_prompt = AsyncMock()
        self.agy.send_btw_prompt = AsyncMock()
        self.agy.cancel_btw = AsyncMock()
        self.agy.respond_permission = AsyncMock()

        ws = _FakeEndpointWS({"view": "home", "profile": "agy"})
        task = asyncio.create_task(self.ws_endpoint(ws))
        try:
            await asyncio.sleep(0.03)
            self.assertEqual(get_ws_view(self.pool, ws), ("agy", None, VIEW_HOME))
            self.assertEqual(len(ws.sent), 1)
            self.assertEqual(ws.sent[0]["type"], "view_state")
            vs_data = ws.sent[0]["data"]
            self.assertEqual(vs_data["mode"], "home")
            self.assertEqual(vs_data["current_profile"], "agy")
            self.assertEqual(vs_data["reason"], "")
            # Initial home carries safe global-only status (counting mgr.session_id too)
            self.assertTrue(vs_data["connected"])
            self.assertEqual(vs_data["bg_busy_count"], 1)
            self.assertEqual(vs_data["bg_perm_count"], 1)
            self.assertEqual(vs_data["unread_summary"]["total_unread"], 1)
            for forbidden in ("session_id", "items", "title", "workdir", "is_busy", "current_mode", "current_model"):
                self.assertNotIn(forbidden, vs_data)
            # Home connect must NOT mark unread session read
            self.assertEqual(self.agy.get_unread_count("s_agy_1"), 1)

            # Visibility & request_snapshot must keep home unbound
            await ws.incoming.put(json.dumps({"type": "client_visibility", "visible": True}))
            await ws.incoming.put(json.dumps({"type": "request_snapshot"}))
            await asyncio.sleep(0.03)
            self.assertEqual(self.agy.get_unread_count("s_agy_1"), 1)
            self.assertEqual(ws.sent[-1]["type"], "view_state")
            self.assertFalse(any(m["type"] == "snapshot" for m in ws.sent))

            # Session-bound actions must NOT execute on mgr.session_id
            for payload in (
                {"type": "prompt", "text": "hello"},
                {"type": "cancel"},
                {"type": "queue_remove", "queue_id": "q1"},
                {"type": "queue_clear"},
                {"type": "queue_run_next"},
                {"type": "queue_steer", "queue_id": "q1"},
                {"type": "btw_prompt", "question": "q"},
                {"type": "btw_cancel", "btw_id": "b1"},
                {"type": "set_mode", "mode_id": "auto"},
                {"type": "set_model", "model_id": "m1"},
                {"type": "permission_response", "key": "k1"},
            ):
                await ws.incoming.put(json.dumps(payload))
            await asyncio.sleep(0.05)

            self.agy.send_prompt.assert_not_awaited()
            self.agy.cancel_current_turn.assert_not_awaited()
            self.agy.set_mode.assert_not_awaited()
            self.agy.set_model.assert_not_awaited()
            self.agy.remove_queued_prompt.assert_not_awaited()
            self.agy.clear_queued_prompts.assert_not_awaited()
            self.agy.run_next_queued_prompt.assert_not_awaited()
            self.agy.steer_queued_prompt.assert_not_awaited()
            self.agy.send_btw_prompt.assert_not_awaited()
            self.agy.cancel_btw.assert_not_awaited()
            self.agy.respond_permission.assert_not_awaited()
        finally:
            await self._close_ws(ws, task)

    async def test_home_broadcast_isolation_and_sidebar_updates_allowed(self):
        ws_home = _FakeEndpointWS({"view": "home", "profile": "agy"})
        ws_sess = _FakeEndpointWS({"view": "session", "profile": "agy", "session": "s_agy_1"})
        t1 = asyncio.create_task(self.ws_endpoint(ws_home))
        t2 = asyncio.create_task(self.ws_endpoint(ws_sess))
        try:
            await asyncio.sleep(0.04)
            self.assertEqual(ws_home.sent[0]["type"], "view_state")
            self.assertEqual(ws_sess.sent[0]["type"], "snapshot")
            ws_home.sent.clear()
            ws_sess.sent.clear()

            # Chat / session-bound broadcasts must NEVER reach ws_home
            await self.agy.broadcast({"type": "item_upsert", "data": {"id": "m1"}}, sid="s_agy_1")
            await self.agy.broadcast({"type": "text_delta", "data": {"delta": "x"}}, sid="s_agy_1")
            await self.agy.broadcast({"type": "snapshot", "data": self.agy.get_snapshot(sid="s_agy_1")})
            await self.agy.broadcast({"type": "permission_request", "data": {"key": "p1"}})
            await self.agy._emit_btw_event({"origin_ws": ws_home, "source_sid": "s_agy_1"}, {"type": "btw_delta", "data": {"delta": "x"}})
            await asyncio.sleep(0.02)
            self.assertEqual(ws_home.sent, [])
            self.assertTrue(len(ws_sess.sent) >= 3)

            # broadcast_status sends safe global-only status to ws_home (NO bound session/body)
            self.agy._runtimes["s_agy_1"].is_busy = True
            self.agy._runtimes["s_agy_1"].pending_permissions["p1"] = {"key": "p1"}
            await self.agy.broadcast_status()
            await asyncio.sleep(0.02)
            self.assertEqual([m["type"] for m in ws_home.sent], ["status"])
            st = ws_home.sent[0]["data"]
            self.assertTrue(st["connected"])
            self.assertEqual(st["current_profile"], "agy")
            self.assertEqual(st["bg_busy_count"], 1)
            self.assertEqual(st["bg_perm_count"], 1)
            for forbidden in ("session_id", "items", "title", "workdir", "is_busy", "current_mode", "current_model"):
                self.assertNotIn(forbidden, st)
            self.assertNotIn("session_id", ws_home.sent[0])

            # Sidebar & unread updates MUST reach ws_home
            await self.agy.broadcast({"type": "sessions_changed"})
            self.agy.increment_unread("s_agy_1")
            await self.agy.broadcast_unread_update()
            await asyncio.sleep(0.02)
            home_types = [m["type"] for m in ws_home.sent]
            self.assertIn("sessions_changed", home_types)
            self.assertIn("unread_update", home_types)
        finally:
            await self._close_ws(ws_home, t1)
            await self._close_ws(ws_sess, t2)

    async def test_ws_view_session_confirmed_removed_invalid_and_transient(self):
        # 1. Missing session param with view=session -> home reason=invalid
        ws_missing = _FakeEndpointWS({"view": "session", "profile": "agy"})
        t1 = asyncio.create_task(self.ws_endpoint(ws_missing))
        await asyncio.sleep(0.03)
        self.assertEqual(get_ws_view(self.pool, ws_missing), ("agy", None, VIEW_HOME))
        self.assertEqual(ws_missing.sent[0]["data"]["reason"], "invalid")
        await self._close_ws(ws_missing, t1)

        # 2. Removed session -> home reason=removed
        self.agy._add_hidden_sessions({"s_removed"})
        ws_rem = _FakeEndpointWS({"view": "session", "profile": "agy", "session": "s_removed"})
        t2 = asyncio.create_task(self.ws_endpoint(ws_rem))
        await asyncio.sleep(0.03)
        self.assertEqual(get_ws_view(self.pool, ws_rem), ("agy", None, VIEW_HOME))
        self.assertEqual(ws_rem.sent[0]["data"]["reason"], "removed")
        await self._close_ws(ws_rem, t2)

        # 3. Confirmed invalid session (not found) -> home reason=invalid
        self.agy.switch_session = AsyncMock(side_effect=RuntimeError("session not found"))
        ws_inv = _FakeEndpointWS({"view": "session", "profile": "agy", "session": "s_missing"})
        t3 = asyncio.create_task(self.ws_endpoint(ws_inv))
        await asyncio.sleep(0.03)
        self.assertEqual(get_ws_view(self.pool, ws_inv), ("agy", None, VIEW_HOME))
        self.assertEqual(ws_inv.sent[0]["data"]["reason"], "invalid")
        await self._close_ws(ws_inv, t3)

        # 4. Transient failure retains target without switching to unrelated mgr.session_id
        self.agy.switch_session = AsyncMock(side_effect=asyncio.TimeoutError("rpc timeout"))
        ws_tr = _FakeEndpointWS({"view": "session", "profile": "agy", "session": "s_slow"})
        t4 = asyncio.create_task(self.ws_endpoint(ws_tr))
        await asyncio.sleep(0.03)
        self.assertEqual(get_ws_view(self.pool, ws_tr), ("agy", "s_slow", VIEW_SESSION))
        self.assertEqual([m["type"] for m in ws_tr.sent], ["toast"])
        self.assertEqual(ws_tr.sent[0]["data"]["level"], "error")
        await self._close_ws(ws_tr, t4)

    async def test_legacy_ws_connection_preserved(self):
        ws = _FakeEndpointWS({"profile": "agy"})
        task = asyncio.create_task(self.ws_endpoint(ws))
        try:
            await asyncio.sleep(0.03)
            self.assertEqual(get_ws_view(self.pool, ws), ("agy", "s_agy_1", VIEW_SESSION))
            self.assertEqual(ws.sent[0]["type"], "snapshot")
            self.assertEqual(ws.sent[0]["data"]["session_id"], "s_agy_1")
        finally:
            await self._close_ws(ws, task)

    async def test_go_home_switch_profile_explicit_open_and_stale_view_seq(self):
        # Allow explicit new_session (general) and switch_session from home
        async def _fake_reset(workdir=None, **kwargs):
            new_sid = "s_gen_1"
            rt = SessionRuntime(new_sid, workdir or str(self.dir_a), "新会话")
            rt.loaded_in_acp = True
            self.agy._runtimes[new_sid] = rt
            return new_sid

        gate = asyncio.Event()
        sw_started = asyncio.Event()

        async def _slow_switch(sid, **kwargs):
            sw_started.set()
            await gate.wait()
            return sid

        self.agy.reset_session = AsyncMock(side_effect=_fake_reset)
        self.agy.switch_session = AsyncMock(side_effect=_slow_switch)
        self.codex.switch_session = AsyncMock(side_effect=asyncio.TimeoutError("codex timeout"))

        ws = _FakeEndpointWS({"view": "home", "profile": "agy"})
        task = asyncio.create_task(self.ws_endpoint(ws))
        try:
            await asyncio.sleep(0.03)
            self.assertEqual(get_ws_view(self.pool, ws), ("agy", None, VIEW_HOME))

            # Explicit new general session from home -> snapshot
            await ws.incoming.put(json.dumps({"type": "new_session", "general": True}))
            await asyncio.sleep(0.04)
            self.assertEqual(get_ws_view(self.pool, ws), ("agy", "s_gen_1", VIEW_SESSION))
            self.assertTrue(any(m["type"] == "snapshot" and m["data"]["session_id"] == "s_gen_1" for m in ws.sent))

            # Start slow switch_session, then immediately go_home -> stale switch must NOT overwrite home
            await ws.incoming.put(json.dumps({"type": "switch_session", "session_id": "s_slow_2"}))
            await asyncio.wait_for(sw_started.wait(), timeout=1.0)
            await ws.incoming.put(json.dumps({"type": "go_home"}))
            await asyncio.sleep(0.03)
            self.assertEqual(get_ws_view(self.pool, ws), ("agy", None, VIEW_HOME))
            self.assertEqual(ws.sent[-1]["type"], "view_state")
            self.assertEqual(ws.sent[-1]["data"]["mode"], "home")
            self.assertEqual(ws.sent[-1]["data"]["current_profile"], "agy")
            self.assertEqual(ws.sent[-1]["data"]["reason"], "")
            self.assertNotIn("session_id", ws.sent[-1]["data"])
            count_before = len(ws.sent)
            gate.set()
            await asyncio.sleep(0.04)
            self.assertEqual(get_ws_view(self.pool, ws), ("agy", None, VIEW_HOME))
            self.assertEqual(len(ws.sent), count_before)

            # switch_profile with view='home' stays unbound on codex (no s_codex_1 snapshot)
            await ws.incoming.put(json.dumps({"type": "switch_profile", "profile": "codex", "view": "home"}))
            await asyncio.sleep(0.04)
            self.assertEqual(get_ws_view(self.pool, ws), ("codex", None, VIEW_HOME))
            self.assertEqual(ws.sent[-1]["type"], "view_state")
            self.assertEqual(ws.sent[-1]["data"]["mode"], "home")
            self.assertEqual(ws.sent[-1]["data"]["current_profile"], "codex")
            self.assertEqual(ws.sent[-1]["data"]["reason"], "")
            self.assertNotIn("session_id", ws.sent[-1]["data"])

            # switch_profile with view='session' & transient failure retains target (no fallback to s_codex_1)
            await ws.incoming.put(json.dumps({
                "type": "switch_profile", "profile": "codex", "view": "session", "session_id": "c_target"
            }))
            await asyncio.sleep(0.04)
            self.assertEqual(get_ws_view(self.pool, ws), ("codex", "c_target", VIEW_SESSION))
            self.assertEqual(ws.sent[-1]["type"], "toast")
            self.assertFalse(any(
                m["type"] == "snapshot" and m["data"].get("session_id") == "s_codex_1" for m in ws.sent
            ))
        finally:
            await self._close_ws(ws, task)

    async def test_notify_profile_ready_does_not_bind_home_client(self):
        pool = ProfileManagerPool.__new__(ProfileManagerPool)
        pool.clients = self.clients
        pool._client_visible = self.client_visible
        pool._client_views = self.client_views
        pool.current_profile = "agy"

        ws_home = _FakeEndpointWS()
        ws_legacy = _FakeEndpointWS()
        self.clients.update({ws_home, ws_legacy})
        self.client_views[ws_home] = {"profile": "agy", "session_id": None, "mode": VIEW_HOME}
        self.client_views[ws_legacy] = {"profile": "agy", "session_id": None, "mode": VIEW_SESSION}

        await pool._notify_profile_ready("agy", self.agy)
        self.assertEqual(self.client_views[ws_home], {"profile": "agy", "session_id": None, "mode": VIEW_HOME})
        self.assertEqual(self.client_views[ws_legacy]["session_id"], "s_agy_1")
        self.assertEqual([m["type"] for m in ws_home.sent], ["status", "sessions_changed"])
        self.assertNotIn("session_id", ws_home.sent[0]["data"])
        self.assertTrue(ws_home.sent[0]["data"]["connected"])
        self.assertEqual([m["type"] for m in ws_legacy.sent], ["snapshot", "sessions_changed"])

    async def test_sessions_api_view_home_returns_unbound(self):
        self.agy._fetch_cached_acp_sessions = AsyncMock(return_value=[])
        _, handlers = build_sessions_router(lambda: "tok", lambda: self.pool)

        res_home = await handlers["get_sessions"](profile="agy", view="home", _token="tok")
        self.assertIsNone(res_home["current_session_id"])
        self.assertEqual(res_home["current_workdir"], "")
        self.assertTrue(all(not s.get("is_current") for s in res_home["sessions"]))

        res_legacy = await handlers["get_sessions"](profile="agy", _token="tok")
        self.assertEqual(res_legacy["current_session_id"], "s_agy_1")
        self.assertTrue(any(s.get("is_current") for s in res_legacy["sessions"]))

    async def test_home_new_session_does_not_hijack_other_tabs_empty_session(self):
        self.store.delete_session("s_agy_1")
        self.agy._runtimes["s_agy_1"].items.clear()
        self.agy._mark_session_empty("s_agy_1")

        ws_tab1 = _FakeEndpointWS()
        ws_tab2 = _FakeEndpointWS()
        self.clients.update({ws_tab1, ws_tab2})
        self.client_views[ws_tab1] = {"profile": "agy", "session_id": "s_agy_1", "mode": VIEW_SESSION}
        self.client_views[ws_tab2] = {"profile": "agy", "session_id": None, "mode": VIEW_HOME}

        self.agy._send_request = AsyncMock(return_value={"sessionId": "s_agy_fresh"})
        new_sid = await self.agy.reset_session(
            workdir=str(self.dir_a), broadcast_all=False, current_sid=None, exclude_ws=ws_tab2
        )
        self.assertEqual(new_sid, "s_agy_fresh")
        self.assertIn("s_agy_1", self.agy._runtimes)


if __name__ == "__main__":
    unittest.main()
