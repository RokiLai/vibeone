import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")
import server
from vibeone.device_binding import HostBindingStore
from vibeone.relay_client import RelayBridgeClient
from vibeone.relay_crypto import decrypt_frame, derive_session_key, encrypt_frame, generate_keypair


class AccountChannelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.bridge = RelayBridgeClient(server.app, "https://example.test", identity_path=root / "id",
                                        client_store=Mock())
        self.identity = self.bridge.identity
        self.store = HostBindingStore(root / "binding")
        self.bridge._accounts.store = self.store
        self.store.save_binding(dict(binding_id="a", status="active", host_id=self.identity.device_id,
                                     device_token="test", host_pubkey=self.identity.public_key_b64,
                                     relay_url="https://example.test"))
        private, public = generate_keypair()
        self.key = derive_session_key(private, self.identity.public_key_b64, self.identity.device_id)
        self.hello = dict(type="account_join", client_id="acct_test", public_key_b64=public, binding_id="a")
        self.responses = asyncio.Queue()

    async def handle(self, msg):
        await self.bridge.handle_relay_message(msg, self.responses.put)

    async def test_account_access_rpc_and_local_unbind(self):
        await self.handle(self.hello)
        self.assertTrue((await self.responses.get())["ok"])
        self.bridge.client_store.authorize_or_check.assert_not_called()
        frame = encrypt_frame(self.key, dict(ch="rpc_req", id="r", path="/api/auth/check"),
                              device_id=self.identity.device_id, client_id="acct_test", seq=1)
        await self.handle(frame)
        result = decrypt_frame(self.key, await asyncio.wait_for(self.responses.get(), 3))
        self.assertEqual(result["status"], 200)
        self.store.clear_all()
        await self.handle(frame)
        self.assertEqual((await self.responses.get())["type"], "client_rejected")
        await self.bridge._send_encrypted(self.responses.put, "acct_test", {"ch": "late"})
        self.assertTrue(self.responses.empty())
        await self.handle(dict(type="client_left", client_id="acct_test"))
        self.assertNotIn("acct_test", self.bridge._client_keys)

    @patch("vibeone.account_channel.config.VIBEONE_RELAY_PUBLIC_URL", "https://public.test")
    async def test_public_binding_with_loopback_relay(self):
        self.store.update_binding(relay_url="https://public.test")
        self.assertFalse(self.bridge._accounts.active("a"))
        self.bridge.relay_url = "ws://127.0.0.1:8767/relay/host"
        self.assertTrue(self.bridge._accounts.active("a"))
        self.store.update_binding(relay_url="https://different.test")
        self.assertFalse(self.bridge._accounts.active("a"))

    async def test_mismatch_and_reconnect(self):
        for changes in [dict(binding_id="b"), dict(public_key_b64="bad"), dict(client_id="legacy")]:
            await self.handle({**self.hello, **changes})
            self.assertFalse((await self.responses.get())["ok"])
        await self.handle(self.hello)
        self.bridge._accounts.clear()
        self.assertFalse(self.bridge._accounts.sessions)
        self.assertFalse(self.bridge._client_keys)
        self.store.update_binding(relay_url="https://other.test")
        await self.handle(self.hello)
        self.assertTrue((await self.responses.get())["ok"])
        self.assertFalse((await self.responses.get())["ok"])
