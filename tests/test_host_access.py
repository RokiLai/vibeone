"""Production Host boundary. Legacy route fixture tests remain separate."""
import json
import os
import unittest
from unittest.mock import AsyncMock, Mock
from fastapi import WebSocketDisconnect
from starlette.websockets import WebSocketState
from vibeone.routes.ws import build_ws_router

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

import server
from vibeone.host_access import HostAccessMiddleware, mark_relay_scope
from vibeone.relay_asgi import invoke_asgi_http
from vibeone.relay_client import RelayBridgeClient


class HostAccessTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, path="/api/auth/check", headers=None, remote=False, internal=False):
        async def app(scope, receive, send):
            if remote:
                scope["client"] = ("192.0.2.1", 12345)
            await server.app(scope, receive, send)
        return await invoke_asgi_http(app, "GET", path, headers=headers or {},
                                      auth_token=server.config.VIBEONE_WEB_TOKEN if remote or internal else "",
                                      relay_internal=internal)

    async def test_loopback_only(self):
        for host in ("localhost", "127.0.0.1", "[::1]:8766"):
            code, _, raw = await self.request(headers={"host":host, "origin":"http://"+host})
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(raw)["ok"])
        for h in ({"host":"remote.test"}, {"host":"[broken"}, {"origin":"null"},
                  {"origin":"http://example.test"}, {"origin":"https://127.0.0.1"},
                  {"x-forwarded-proto":"https"}, {"sec-fetch-site":"cross-site"},
                  {"forwarded":"for=127.0.0.1"}, {"x-forwarded-for":"127.0.0.1"}):
            self.assertEqual((await self.request(headers=h))[0], 403, h)
        self.assertEqual((await self.request(remote=True))[0], 403)
        self.assertEqual((await self.request(headers={"host":"relay.example"}, internal=True))[0], 200)

    async def test_websocket_sources(self):
        for peer, origin, query, internal, allowed in (
            ("127.0.0.1","http://localhost:8766",b"",False,True),
            ("::1","http://bad.test",b"",False,False),
            ("192.0.2.3","http://localhost:8766",b"",False,False),
            ("127.0.0.1","http://localhost:8766",b"profile=muse",False,False),
            ("127.0.0.1","http://localhost:8766",b"profile=muse",True,False),
            ("127.0.0.1","http://localhost:8766",b"profile=codex",True,True),
        ):
            scope = dict(type="websocket", scheme="ws", path="/ws", client=(peer, 3456),
                         query_string=query, headers=[(b"host",b"localhost:8766"),(b"origin",origin.encode())])
            if internal:
                mark_relay_scope(scope)
            app, send = AsyncMock(), AsyncMock()
            await HostAccessMiddleware(app)(scope, AsyncMock(), send)
            self.assertEqual(app.await_count, int(allowed))
            if not allowed:
                self.assertEqual(send.await_args.args[0]["code"], 4403)

    async def test_no_local_muse_or_legacy_login(self):
        paths = {route.path for route in server.app.routes}
        for path in ("/api/auth", "/api/auth/token", "/api/logout", "/api/auth/qr/session",
                     "/api/auth/passkey/login/options", "/api/auth/passkey/register/options",
                     "/api/auth/passkey/bind-qr", "/api/relay/muse-token", "/api/relay/passkey/grant",
                     "/api/relay/qr/session/{qr_token}", "/api/relay/clients/approve"):
            self.assertNotIn(path, paths)
        self.assertIn("/api/relay/binding/{action}", paths)
        self.assertFalse(any(p.startswith("/api/muse") for p in paths))
        self.assertFalse(hasattr(server.app.state, "muse_manager"))
        self.assertIsNone(server.manager.muse_store)
        self.assertFalse(server.config.is_muse_enabled())
        self.assertNotIn("muse", [p["name"] for p in server.config.list_agy_profiles("muse")])
        with self.assertRaises(ValueError):
            server.manager.get_manager("muse")
        for path in ("/api/profiles", "/api/sessions", "/api/quota"):
            self.assertEqual((await self.request(path+"?profile=muse"))[0], 403)
        response = AsyncMock()
        await RelayBridgeClient.handle_relay_message(None, {"type":"muse_http_req","req_id":"legacy"}, response)
        self.assertEqual(response.await_args.args[0]["status"], 410)

    async def test_ws_muse_switch_never_changes_project(self):
        manager = Mock(clients=set(), _client_visible={})
        manager.active.current_profile = 'codex'
        manager.active.session_id = 'local'
        manager.active.mark_session_read.return_value = False
        manager.active.get_snapshot.return_value = {}
        manager.send_ws_text = AsyncMock(return_value=True)
        ws = Mock(query_params={}, client_state=WebSocketState.CONNECTED)
        ws.accept = AsyncMock()
        ws.receive_text = AsyncMock(side_effect=[
            json.dumps({'type':'switch_profile', 'profile':'muse'}), WebSocketDisconnect()])
        _, handlers = build_ws_router(lambda: manager, lambda _: True, lambda _: True)
        await handlers['websocket_endpoint'](ws)
        manager.set_client_view.assert_called_once_with(ws, 'codex', 'local')
        manager.ensure_profile_ready.assert_not_called()
        self.assertEqual(json.loads(manager.send_ws_text.await_args.args[1])['data']['code'], 'profile_unavailable')
