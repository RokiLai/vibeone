"""Tests for strict 127.0.0.1-only no-auth boundary and direct public Passkey QR binding."""

import json
import os
import unittest

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import FastAPI

import server
from vibeone.auth_http import is_direct_loopback_request
from vibeone.relay_asgi import invoke_asgi_http


class LoopbackAuthAndDirectPasskeyQrTest(unittest.IsolatedAsyncioTestCase):
    def test_is_direct_loopback_request_strict_boundaries(self):
        # True loopback without proxy headers
        self.assertTrue(is_direct_loopback_request("127.0.0.1", {"Host": "127.0.0.1:8766"}))
        self.assertTrue(is_direct_loopback_request("127.0.0.1", {"Host": "localhost:8766"}))
        self.assertTrue(is_direct_loopback_request("::1", {"Host": "[::1]:8766"}))

        # LAN IP must NEVER bypass auth
        self.assertFalse(is_direct_loopback_request("192.168.1.50", {"Host": "192.168.1.50:8766"}))
        self.assertFalse(is_direct_loopback_request("10.0.0.5", {"Host": "localhost:8766"}))

        # Public Host or any reverse-proxy header must NEVER bypass auth
        self.assertFalse(is_direct_loopback_request("127.0.0.1", {"Host": "agy.rokilai.online"}))
        self.assertFalse(
            is_direct_loopback_request(
                "127.0.0.1",
                {"Host": "127.0.0.1:8766", "X-Forwarded-For": "203.0.113.9"},
            )
        )
        self.assertFalse(
            is_direct_loopback_request(
                "127.0.0.1",
                {"Host": "127.0.0.1:8766", "X-Real-IP": "192.168.1.2"},
            )
        )
        self.assertFalse(
            is_direct_loopback_request(
                "127.0.0.1",
                {"Host": "127.0.0.1:8766", "X-Forwarded-Host": "agy.rokilai.online"},
            )
        )

    async def test_direct_passkey_bind_qr_and_register_options(self):
        # Preserve the legacy protocol assertions on an isolated router. The
        # production application rejects these routes in test_host_access.
        self.legacy_app = FastAPI()
        self.legacy_app.include_router(server.build_auth_router(
            server.require_http_auth, lambda: server.store, legacy_direct_login=True)[0])
        # 1. Invalid bind_token rejected with 403
        st, _, _ = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            "/api/auth/passkey/register/options",
            headers={"host": "agy.rokilai.online", "content-type": "application/json"},
            body=json.dumps({"bind_token": "dbk_invalid"}).encode(),
        )
        self.assertEqual(st, 403)

        # 2. Authorized host generates QR bind token & SVG
        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            "/api/auth/passkey/bind-qr",
            headers={"content-type": "application/json"},
            body=json.dumps({"public_url": "https://agy.rokilai.online"}).encode(),
            auth_token=server.config.VIBEONE_WEB_TOKEN,
        )
        self.assertEqual(st, 200)
        created = json.loads(body.decode())
        self.assertIn("?direct_bind=", created["bind_url"])
        self.assertIn("<svg ", created["svg"])
        tok = created["bind_token"]

        # 3. Public client uses bind_token without auth cookie/token -> gets WebAuthn options
        st, _, body = await invoke_asgi_http(
            self.legacy_app,
            "POST",
            "/api/auth/passkey/register/options",
            headers={
                "host": "agy.rokilai.online",
                "x-forwarded-proto": "https",
                "content-type": "application/json",
            },
            body=json.dumps({"bind_token": tok}).encode(),
        )
        self.assertEqual(st, 200)
        opts = json.loads(body.decode())
        self.assertEqual(opts["rp"]["id"], "agy.rokilai.online")
        self.assertTrue(opts["challenge"])


if __name__ == "__main__":
    unittest.main()
