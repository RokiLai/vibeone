"""Host-side tests for RelayBridgeClient pairing and reconnect authorization."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import FastAPI
from vibeone.relay_client import RelayBridgeClient
from vibeone.relay_crypto import generate_keypair
from vibeone.relay_store import RelayClientStore


class RelayHostAuthorizationTest(unittest.IsolatedAsyncioTestCase):
    async def test_host_rejects_unpaired_new_client_but_allows_paired_reconnect(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-antispf-") as tmp:
            tmp_path = Path(tmp)
            bridge = RelayBridgeClient(
                app=FastAPI(),
                relay_url="ws://127.0.0.1:8766",
                identity_path=tmp_path / "id.json",
                auth_token="tok",
                client_store=RelayClientStore(tmp_path / "host.db"),
            )
            _, stranger_pub = generate_keypair()
            _, legit_pub = generate_keypair()

            async def noop_send(_env):
                pass

            # Stranger without paired=True is rejected
            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": "cli_stranger", "public_key_b64": stranger_pub, "paired": False},
                noop_send,
            )
            self.assertNotIn("cli_stranger", bridge._client_keys)

            # Legit client pairs once with paired=True
            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": "cli_legit", "public_key_b64": legit_pub, "paired": True},
                noop_send,
            )
            self.assertIn("cli_legit", bridge._client_keys)

            # Subsequent reconnect without paired=True succeeds because client_id+pub is saved
            await bridge.handle_relay_message({"type": "client_left", "client_id": "cli_legit"}, noop_send)
            self.assertNotIn("cli_legit", bridge._client_keys)
            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": "cli_legit", "public_key_b64": legit_pub, "paired": False},
                noop_send,
            )
            self.assertIn("cli_legit", bridge._client_keys)


if __name__ == "__main__":
    unittest.main()
