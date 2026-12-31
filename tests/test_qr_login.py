"""Tests for Direct & Relay cross-mode QR login, session revocation, and scanner JS."""

from functools import partial
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import FastAPI

import server  # noqa: E402
from vibeone import SessionStore, config  # noqa: E402
from vibeone.relay_asgi import invoke_asgi_http as asgi_request  # noqa: E402
from vibeone.routes import auth as auth_routes  # noqa: E402


# The fixture exercises the old proxy headers and real bearer/cookie checks
# through the in-memory transport. No public routes are added to server.app.
invoke_asgi_http = partial(asgi_request, relay_internal=True)


class QrLoginAndScannerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.test_store = SessionStore(Path(self._tmp.name) / "qr_test.db")
        self._orig_store = server.store
        server.store = self.test_store
        # Preserve the legacy protocol assertions on an isolated router. The
        # production application rejects these routes in test_host_access.
        self.legacy_app = FastAPI()
        self.legacy_app.include_router(server.build_auth_router(
            server.require_http_auth, lambda: server.store, legacy_direct_login=True)[0])
        self.legacy_app.include_router(server.build_relay_router(
            server.require_http_auth, lambda: server.relay_bridge, legacy_pairing=True)[0])
        auth_routes._DIRECT_QR_STORE.clear()
        server._AUTH_FAILURES.clear()
        server._AUTH_LOCKOUTS.clear()

    def tearDown(self) -> None:
        server.store = self._orig_store
        self.test_store._conn.close()
        self._tmp.cleanup()
        auth_routes._DIRECT_QR_STORE.clear()
        server._AUTH_FAILURES.clear()
        server._AUTH_LOCKOUTS.clear()

    async def test_direct_qr_login_lifecycle_and_replay_protection(self) -> None:
        # 1. Create QR session (unauthenticated)
        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            "/api/auth/qr/session",
            headers={
                "host": "agy.rokilai.online",
                "x-forwarded-proto": "https",
                "content-type": "application/json",
            },
            body=json.dumps({"label": "MacChrome"}).encode(),
        )
        self.assertEqual(st, 200)
        created = json.loads(body.decode())
        tok = created["qr_token"]
        secret = created["poll_secret"]
        self.assertTrue(tok.startswith("dqr_"))
        self.assertTrue(secret.startswith("dqs_"))
        self.assertEqual(created["login_url"], f"https://agy.rokilai.online/?direct_login={tok}")
        self.assertIn("<svg ", created["svg"])

        # 2. Claim while pending with valid secret -> pending, no cookie
        st, hdrs, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/claim",
            headers={"host": "agy.rokilai.online", "content-type": "application/json"},
            body=json.dumps({"poll_secret": secret}).encode(),
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body.decode())["status"], "pending")
        self.assertNotIn("set-cookie", hdrs)

        # 3. Claim with wrong poll_secret -> 403
        st, hdrs, _ = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/claim",
            headers={"host": "agy.rokilai.online", "content-type": "application/json"},
            body=json.dumps({"poll_secret": "dqs_wrong"}).encode(),
        )
        self.assertEqual(st, 403)
        self.assertNotIn("set-cookie", hdrs)

        # 4. Unauthenticated inspection/approval -> 401
        st_get_unauth, _, _ = await invoke_asgi_http(
            self.legacy_app,
            "GET",
            f"/api/auth/qr/session/{tok}",
            headers={"host": "agy.rokilai.online"},
        )
        st_apr_unauth, _, _ = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/approve",
            headers={"host": "agy.rokilai.online"},
        )
        self.assertEqual(st_get_unauth, 401)
        self.assertEqual(st_apr_unauth, 401)

        # 5. Authenticated inspection must not leak poll_secret
        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "GET",
            f"/api/auth/qr/session/{tok}",
            headers={"host": "agy.rokilai.online"},
            auth_token=config.VIBEONE_WEB_TOKEN,
        )
        self.assertEqual(st, 200)
        info = json.loads(body.decode())
        self.assertEqual(info["status"], "pending")
        self.assertEqual(info["label"], "MacChrome")
        self.assertNotIn("poll_secret", info)

        # 6. Authenticated approval -> 200; re-approving -> 404
        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/approve",
            headers={"host": "agy.rokilai.online"},
            auth_token=config.VIBEONE_WEB_TOKEN,
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body.decode())["status"], "approved")

        st_dup, _, _ = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/approve",
            headers={"host": "agy.rokilai.online"},
            auth_token=config.VIBEONE_WEB_TOKEN,
        )
        self.assertEqual(st_dup, 404)

        # 7. Claim approved session -> issues HttpOnly Secure cookie once
        st, hdrs, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/claim",
            headers={
                "host": "agy.rokilai.online",
                "x-forwarded-proto": "https",
                "content-type": "application/json",
            },
            body=json.dumps({"poll_secret": secret}).encode(),
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body.decode())["status"], "approved")
        set_cookie = hdrs.get("set-cookie", "")
        self.assertIn(f"{config.AUTH_COOKIE_NAME}=v1s_", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("Secure", set_cookie)
        issued = set_cookie.split(f"{config.AUTH_COOKIE_NAME}=", 1)[1].split(";", 1)[0]
        self.assertTrue(server._is_authorized_token(issued))

        # 8. Replay claim of consumed session -> expired, no cookie
        st, hdrs, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            f"/api/auth/qr/session/{tok}/claim",
            headers={"host": "agy.rokilai.online", "content-type": "application/json"},
            body=json.dumps({"poll_secret": secret}).encode(),
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body.decode())["status"], "expired")
        self.assertNotIn("set-cookie", hdrs)

        # 9. Expired pending session reports expired
        sess2 = auth_routes._DIRECT_QR_STORE.create_session(label="Old", client_ip="1.2.3.4")
        sess2.expires_at = time.time() - 5.0
        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "GET",
            f"/api/auth/qr/session/{sess2.token}",
            headers={"host": "agy.rokilai.online"},
            auth_token=config.VIBEONE_WEB_TOKEN,
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body.decode())["status"], "expired")

    async def test_revoke_other_direct_sessions(self) -> None:
        s1 = self.test_store.create_auth_session()
        s2 = self.test_store.create_auth_session()
        self.assertEqual(self.test_store.count_auth_sessions(), 2)

        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            "/api/auth/sessions/revoke-others",
            headers={
                "host": "agy.rokilai.online",
                "cookie": f"{config.AUTH_COOKIE_NAME}={s1}",
            },
        )
        self.assertEqual(st, 200)
        data = json.loads(body.decode())
        self.assertEqual(data["revoked"], 1)
        self.assertEqual(data["remaining"], 1)
        self.assertTrue(server._is_authorized_token(s1))
        self.assertFalse(server._is_authorized_token(s2))

    async def test_host_relay_qr_proxy_routes(self) -> None:
        # Invalid token & unauthenticated checks
        st_unauth, _, _ = await invoke_asgi_http(
            self.legacy_app,
            "GET",
            "/api/relay/qr/session/qr_validtoken123",
            headers={"host": "agy.rokilai.online"},
        )
        self.assertEqual(st_unauth, 401)

        st_bad, _, _ = await invoke_asgi_http(
            self.legacy_app,
            "GET",
            "/api/relay/qr/session/invalid_token",
            headers={"host": "agy.rokilai.online"},
            auth_token=config.VIBEONE_WEB_TOKEN,
        )
        self.assertEqual(st_bad, 400)

        mock_bridge = MagicMock()
        mock_bridge.relay_url = "wss://vibeone.rokilai.online/relay/host"
        mock_bridge.identity = SimpleNamespace(device_id="dev_host1", public_key_b64="hostPubB64==")
        mock_bridge.approve_client.return_value = True

        orig_bridge = server.relay_bridge
        server.relay_bridge = mock_bridge
        try:
            def _fake_http(method: str, url: str, payload=None, timeout: float = 8.0):
                if method == "GET" and url.endswith("/relay/qr/session/qr_abcdef123456"):
                    return 200, {
                        "status": "pending",
                        "client_id": "cli_ipad",
                        "public_key_b64": "cliPubB64==",
                        "label": "iPad Safari",
                    }
                if method == "POST" and url.endswith("/relay/qr/session/qr_abcdef123456/approve"):
                    self.assertEqual(payload, {"device_id": "dev_host1", "host_pub_b64": "hostPubB64=="})
                    return 200, {"ok": True, "status": "approved"}
                return 200, {"status": "expired"}

            with patch("vibeone.routes.relay._relay_http_json", side_effect=_fake_http):
                st_get, _, body_get = await invoke_asgi_http(
                    self.legacy_app,
                    "GET",
                    "/api/relay/qr/session/qr_abcdef123456",
                    headers={"host": "agy.rokilai.online"},
                    auth_token=config.VIBEONE_WEB_TOKEN,
                )
                self.assertEqual(st_get, 200)
                self.assertEqual(json.loads(body_get.decode())["client_id"], "cli_ipad")

                st_apr, _, body_apr = await invoke_asgi_http(
                    self.legacy_app,
                    "POST",
                    "/api/relay/qr/session/qr_abcdef123456/approve",
                    headers={"host": "agy.rokilai.online"},
                    auth_token=config.VIBEONE_WEB_TOKEN,
                )
                self.assertEqual(st_apr, 200)
                self.assertEqual(json.loads(body_apr.decode())["device_id"], "dev_host1")
                mock_bridge.approve_client.assert_called_once_with("cli_ipad", "cliPubB64==", label="iPad Safari")

                # Expired session must not approve client
                mock_bridge.approve_client.reset_mock()
                st_exp, _, _ = await invoke_asgi_http(
                    self.legacy_app,
                    "POST",
                    "/api/relay/qr/session/qr_expiredtoken999/approve",
                    headers={"host": "agy.rokilai.online"},
                    auth_token=config.VIBEONE_WEB_TOKEN,
                )
                self.assertEqual(st_exp, 404)
                mock_bridge.approve_client.assert_not_called()
        finally:
            server.relay_bridge = orig_bridge

    async def test_frontend_qr_parser_i18n_and_jsqr_vendor_asset(self) -> None:
        resp_vendor = await server.serve_vendor_asset("jsQR.min.js")
        self.assertEqual(resp_vendor.status_code, 200)
        self.assertEqual(resp_vendor.media_type, "application/javascript")

        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        base = server.config.BASE_DIR
        dict_base = (base / "static" / "app-i18n-dict.js").read_text(encoding="utf-8")
        dict_qr = (base / "static" / "app-i18n-dict-qr.js").read_text(encoding="utf-8")
        i18n_js = (base / "static" / "app-i18n.js").read_text(encoding="utf-8")
        approve_js = (base / "static" / "app-qr-approve.js").read_text(encoding="utf-8")
        scanner_js = (base / "static" / "app-qr-scanner.js").read_text(encoding="utf-8")
        jsqr_src = (base / "vendor" / "jsQR.min.js").read_text(encoding="utf-8")

        harness = f"""
const window = globalThis;
const self = globalThis;
window.confirm = () => true;
window.prompt = () => '';
window.addEventListener = () => {{}};
const localStorage = {{ getItem() {{ return 'en'; }}, setItem() {{}} }};
const navigator = {{ language: 'en-US' }};
class MutationObserver {{
  observe() {{}}
  disconnect() {{}}
}}
const document = {{
  readyState: 'complete',
  documentElement: {{ lang: 'zh-CN' }},
  body: null,
  getElementById() {{ return null; }},
  querySelectorAll() {{ return []; }},
  addEventListener() {{}},
}};
class URLSearchParams {{
  constructor(qs) {{
    this._map = new Map();
    for (const part of String(qs || '').replace(/^\\?/, '').split('&')) {{
      if (!part) continue;
      const idx = part.indexOf('=');
      const k = idx >= 0 ? decodeURIComponent(part.slice(0, idx)) : decodeURIComponent(part);
      const v = idx >= 0 ? decodeURIComponent(part.slice(idx + 1)) : '';
      this._map.set(k, v);
    }}
  }}
  get(k) {{ return this._map.has(k) ? this._map.get(k) : null; }}
}}
class URL {{
  constructor(raw) {{
    const m = String(raw).match(/^([a-zA-Z][a-zA-Z0-9+.-]*):\\/\\/([^\\/?#]+)([^?#]*)(\\?[^#]*)?/);
    if (!m) throw new TypeError('Invalid URL');
    this.protocol = m[1].toLowerCase() + ':';
    this.host = m[2];
    this.origin = this.protocol + '//' + this.host;
    this.search = m[4] || '';
    this.searchParams = new URLSearchParams(this.search);
  }}
}}
{jsqr_src}
{dict_base}
{dict_qr}
{i18n_js}
{approve_js}
{scanner_js}
print(JSON.stringify({{
  hasJsQr: typeof window.jsQR === 'function',
  parsedDirect: VibeQrScanner.parseQrPayload('https://agy.rokilai.online/?direct_login=dqr_abcDEF123456'),
  parsedRelay: VibeQrScanner.parseQrPayload('https://vibeone.rokilai.online/?relay_approve=qr_xyz7890123'),
  rejectedJs: VibeQrScanner.parseQrPayload('javascript:alert(1)'),
  rejectedBadPrefix: VibeQrScanner.parseQrPayload('https://agy.rokilai.online/?direct_login=bad_1234567890'),
  rejectedOtherUrl: VibeQrScanner.parseQrPayload('https://example.com/?foo=bar'),
  enLabel: window.tVibeOne('扫一扫'),
  enDynamicDirect: window.tVibeOne('允许新设备（Chrome · 1.2.3.4）直接登录本机吗？'),
  enDynamicRelay: window.tVibeOne('允许新设备（iPad）通过中继连接到你的本机吗？'),
  enRevokeToast: window.tVibeOne('已退出其他 3 台直连设备'),
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertTrue(out["hasJsQr"])
        self.assertEqual(
            out["parsedDirect"],
            {"kind": "direct_login", "token": "dqr_abcDEF123456", "origin": "https://agy.rokilai.online"},
        )
        self.assertEqual(
            out["parsedRelay"],
            {"kind": "relay_approve", "token": "qr_xyz7890123", "origin": "https://vibeone.rokilai.online"},
        )
        self.assertIsNone(out["rejectedJs"])
        self.assertIsNone(out["rejectedBadPrefix"])
        self.assertIsNone(out["rejectedOtherUrl"])
        self.assertEqual(out["enLabel"], "Scan QR")
        self.assertEqual(out["enDynamicDirect"], "Allow new device (Chrome · 1.2.3.4) to sign in directly to your computer?")
        self.assertEqual(out["enDynamicRelay"], "Allow new device (iPad) to connect via relay to your computer?")
        self.assertEqual(out["enRevokeToast"], "Signed out 3 other direct device(s)")


if __name__ == "__main__":
    unittest.main()
