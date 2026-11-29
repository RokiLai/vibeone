"""Tests for multi-user relay access keys, device isolation, and one-time pairing enforcement."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import FastAPI
from relay.rooms import RelayRoomRegistry
from relay.users import RelayUserStore
from vibeone.relay_client import RelayBridgeClient
from vibeone.relay_crypto import generate_keypair
from vibeone.relay_store import RelayClientStore


class RelayMultiUserSecurityTest(unittest.IsolatedAsyncioTestCase):
    def test_user_store_access_key_device_binding_and_revocation(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-users-") as tmp:
            store = RelayUserStore(Path(tmp) / "relay.db")
            alice, alice_key = store.create_user("alice", max_hosts=2)
            bob, bob_key = store.create_user("bob", max_hosts=1)

            self.assertEqual(store.authenticate(alice_key).user_id, alice.user_id)
            self.assertEqual(store.authenticate(bob_key).user_id, bob.user_id)
            self.assertIsNone(store.authenticate("vb_live_invalid"))

            # Device ownership prevents cross-user hijacking
            self.assertTrue(store.bind_device("dev_a1", alice.user_id))
            self.assertTrue(store.bind_device("dev_a1", alice.user_id))
            self.assertFalse(store.bind_device("dev_a1", bob.user_id))

            store.add_bytes(alice.user_id, 4096)
            listed = {u["name"]: u for u in store.list_users()}
            self.assertEqual(listed["alice"]["bytes_relayed"], 4096)
            self.assertEqual(listed["alice"]["device_count"], 1)

            # Disabling revokes authentication immediately
            self.assertTrue(store.set_disabled("alice", True))
            self.assertIsNone(store.authenticate(alice_key))
            self.assertTrue(store.set_disabled("alice", False))
            self.assertIsNotNone(store.authenticate(alice_key))

    def test_room_max_hosts_and_one_time_pair_code_consumption(self):
        rooms = RelayRoomRegistry(pair_ttl_seconds=120)
        rooms.register_host("dev_1", "pub_1", "sec_1", object(), user_id="usr_1", max_hosts=1)
        with self.assertRaises(OverflowError):
            rooms.register_host("dev_2", "pub_2", "sec_2", object(), user_id="usr_1", max_hosts=1)

        entry = rooms.create_pair_code("dev_1")
        self.assertFalse(rooms.consume_pair_code(entry.code, "dev_other"))
        self.assertTrue(rooms.consume_pair_code(entry.code, "dev_1"))
        # One-time: second consume must fail
        self.assertFalse(rooms.consume_pair_code(entry.code, "dev_1"))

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
