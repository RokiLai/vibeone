import asyncio
import json
import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import WebSocketDisconnect
from starlette.websockets import WebSocketState

from vibeone.routes.ws import build_ws_router


class _FakeWebSocket:
    def __init__(self, query_params=None):
        self.query_params = query_params or {}
        self.client_state = WebSocketState.CONNECTED
        self.accepted = False
        self.closed = None
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.sent = []

    async def accept(self):
        self.accepted = True

    async def close(self, code: int = 1000, reason: str = ""):
        self.closed = (code, reason)
        self.client_state = WebSocketState.DISCONNECTED

    async def receive_text(self) -> str:
        item = await self.incoming.get()
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeProfileManager:
    def __init__(self, profile: str, session_id: str, workdir: str = "/tmp/demo"):
        self.current_profile = profile
        self.session_id = session_id
        self.workdir = workdir
        self._runtimes = {session_id: SimpleNamespace(workdir=workdir)}
        self.reset_gate = None
        self.reset_started = asyncio.Event()
        self.reset_cancelled = asyncio.Event()

    def get_snapshot(self, sid=None):
        return {"profile": self.current_profile, "session_id": sid or self.session_id, "items": []}

    async def reset_session(self, workdir=None, **kwargs):
        self.reset_started.set()
        if self.reset_gate is not None:
            try:
                await self.reset_gate.wait()
            except asyncio.CancelledError:
                self.reset_cancelled.set()
                raise
        new_sid = f"{self.current_profile}-new"
        self.session_id = new_sid
        self._runtimes[new_sid] = SimpleNamespace(workdir=workdir or self.workdir)
        return new_sid


class _FakePool:
    def __init__(self, managers, active_profile: str):
        self._managers = dict(managers)
        self.active = self._managers[active_profile]
        self.current_profile = active_profile
        self.clients = set()
        self._client_visible = {}
        self._client_views = {}

    def get_manager(self, profile: str):
        return self._managers[profile]

    async def ensure_profile_ready(self, profile: str):
        return self._managers[profile], False

    def get_client_view(self, ws):
        view = self._client_views.get(ws)
        if not view:
            return self.active.current_profile, self.active.session_id
        return view["profile"], view["session_id"]

    def set_client_view(self, ws, profile: str, session_id: str):
        self._client_views[ws] = {"profile": profile, "session_id": session_id}

    async def send_ws_text(self, ws, payload: str) -> bool:
        if ws.client_state != WebSocketState.CONNECTED:
            return False
        ws.sent.append(json.loads(payload))
        return True

    def remove_client(self, ws):
        self.clients.discard(ws)
        self._client_visible.pop(ws, None)
        self._client_views.pop(ws, None)


class WsNonBlockingTests(unittest.IsolatedAsyncioTestCase):
    async def test_ping_responds_while_new_session_is_blocked(self):
        agy_mgr = _FakeProfileManager("agy2", "s-agy-1")
        agy_mgr.reset_gate = asyncio.Event()
        pool = _FakePool({"agy2": agy_mgr}, active_profile="agy2")
        _, handlers = build_ws_router(
            get_manager=lambda: pool,
            verify_ws_origin_fn=lambda ws: True,
            verify_ws_auth_fn=lambda ws: True,
        )
        ws = _FakeWebSocket()
        endpoint_task = asyncio.create_task(handlers["websocket_endpoint"](ws))

        await asyncio.sleep(0.02)
        self.assertEqual(ws.sent[0]["type"], "snapshot")

        await ws.incoming.put(json.dumps({"type": "new_session"}))
        await asyncio.wait_for(agy_mgr.reset_started.wait(), timeout=1.0)

        # Ping must be answered immediately even though new_session is still blocked.
        await ws.incoming.put(json.dumps({"type": "ping"}))
        await asyncio.sleep(0.05)
        self.assertTrue(any(m.get("type") == "pong" for m in ws.sent))

        agy_mgr.reset_gate.set()
        await asyncio.sleep(0.05)
        self.assertEqual(pool.get_client_view(ws), ("agy2", "agy2-new"))

        await ws.incoming.put(WebSocketDisconnect(code=1000))
        await asyncio.wait_for(endpoint_task, timeout=1.0)

    async def test_stale_new_session_does_not_overwrite_switched_profile(self):
        agy_mgr = _FakeProfileManager("agy2", "s-agy-1")
        agy_mgr.reset_gate = asyncio.Event()
        codex_mgr = _FakeProfileManager("codex", "s-codex-1")
        pool = _FakePool({"agy2": agy_mgr, "codex": codex_mgr}, active_profile="agy2")
        _, handlers = build_ws_router(
            get_manager=lambda: pool,
            verify_ws_origin_fn=lambda ws: True,
            verify_ws_auth_fn=lambda ws: True,
        )
        ws = _FakeWebSocket()
        endpoint_task = asyncio.create_task(handlers["websocket_endpoint"](ws))

        await asyncio.sleep(0.02)
        await ws.incoming.put(json.dumps({"type": "new_session"}))
        await asyncio.wait_for(agy_mgr.reset_started.wait(), timeout=1.0)

        # User switches to codex while agy2 new_session is hung.
        await ws.incoming.put(json.dumps({"type": "switch_profile", "profile": "codex"}))
        await asyncio.sleep(0.05)
        self.assertEqual(pool.get_client_view(ws), ("codex", "s-codex-1"))

        # Stale agy2 new_session eventually resolves; it must NOT hijack the codex view.
        sent_count_before = len(ws.sent)
        agy_mgr.reset_gate.set()
        await asyncio.sleep(0.05)
        self.assertEqual(pool.get_client_view(ws), ("codex", "s-codex-1"))
        self.assertEqual(len(ws.sent), sent_count_before)

        await ws.incoming.put(WebSocketDisconnect(code=1000))
        await asyncio.wait_for(endpoint_task, timeout=1.0)

    async def test_disconnect_runtime_error_exits_cleanly_and_cancels_pending_actions(self):
        agy_mgr = _FakeProfileManager("agy2", "s-agy-1")
        agy_mgr.reset_gate = asyncio.Event()
        pool = _FakePool({"agy2": agy_mgr}, active_profile="agy2")
        _, handlers = build_ws_router(
            get_manager=lambda: pool,
            verify_ws_origin_fn=lambda ws: True,
            verify_ws_auth_fn=lambda ws: True,
        )
        ws = _FakeWebSocket()
        endpoint_task = asyncio.create_task(handlers["websocket_endpoint"](ws))

        await asyncio.sleep(0.02)
        await ws.incoming.put(json.dumps({"type": "new_session"}))
        await asyncio.wait_for(agy_mgr.reset_started.wait(), timeout=1.0)

        await ws.incoming.put(RuntimeError('WebSocket is not connected. Need to call "accept" first.'))
        await asyncio.wait_for(endpoint_task, timeout=1.0)
        await asyncio.wait_for(agy_mgr.reset_cancelled.wait(), timeout=1.0)
        self.assertNotIn(ws, pool.clients)

    async def test_switch_session_routes_to_owning_profile_even_after_profile_race(self):
        agy_mgr = _FakeProfileManager("agy", "s-agy-1")
        codex_mgr = _FakeProfileManager("codex", "s-codex-1")
        codex_switched = []

        async def codex_switch(sid, **kwargs):
            codex_switched.append(sid)
            codex_mgr.session_id = sid
            return sid

        codex_mgr.switch_session = codex_switch
        pool = _FakePool({"agy": agy_mgr, "codex": codex_mgr}, active_profile="agy")
        pool.store = SimpleNamespace(
            get_session=lambda sid: {"session_id": sid, "profile": "codex"} if sid == "s-codex-owned" else None
        )

        _, handlers = build_ws_router(
            get_manager=lambda: pool,
            verify_ws_origin_fn=lambda ws: True,
            verify_ws_auth_fn=lambda ws: True,
        )
        ws = _FakeWebSocket()
        endpoint_task = asyncio.create_task(handlers["websocket_endpoint"](ws))

        await asyncio.sleep(0.02)
        self.assertEqual(pool.get_client_view(ws), ("agy", "s-agy-1"))

        await ws.incoming.put(json.dumps({"type": "switch_session", "session_id": "s-codex-owned"}))
        await asyncio.sleep(0.05)

        self.assertEqual(codex_switched, ["s-codex-owned"])
        self.assertEqual(pool.get_client_view(ws), ("codex", "s-codex-owned"))
        self.assertEqual(ws.sent[-1]["type"], "snapshot")
        self.assertEqual(ws.sent[-1]["data"]["profile"], "codex")

        await ws.incoming.put(WebSocketDisconnect(code=1000))
        await asyncio.wait_for(endpoint_task, timeout=1.0)


if __name__ == "__main__":
    unittest.main()
