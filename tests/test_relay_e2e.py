"""End-to-end tests for VibeOne E2EE Relay crypto, room registry, and ASGI bridge."""

import asyncio
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

import server
from relay.rooms import RelayRoomRegistry
from vibeone.relay_client import RelayBridgeClient, normalize_relay_host_ws_url
from vibeone.relay_store import RelayClientStore
from vibeone.relay_crypto import (
    RelayIdentity,
    decrypt_frame,
    derive_session_key,
    encrypt_frame,
    generate_keypair,
)


class RelayCryptoAndRoomTest(unittest.TestCase):
    def test_ecdh_session_key_agreement_and_aad_tamper_rejection(self):
        host_priv, host_pub = generate_keypair()
        cli_priv, cli_pub = generate_keypair()
        dev_id = "dev_test_001"
        cli_id = "cli_test_001"

        k_host = derive_session_key(host_priv, cli_pub, dev_id)
        k_cli = derive_session_key(cli_priv, host_pub, dev_id)
        self.assertEqual(k_host, k_cli)
        self.assertEqual(len(k_host), 32)

        payload = {"ch": "rpc_req", "id": "r1", "path": "/api/auth/check", "secret": "hello-e2ee"}
        env = encrypt_frame(k_cli, payload, device_id=dev_id, client_id=cli_id, seq=7)
        self.assertNotIn("hello-e2ee", json.dumps(env))
        self.assertEqual(decrypt_frame(k_host, env), payload)

        # Tampering with sequence number breaks AAD verification
        tampered = dict(env, seq=8)
        with self.assertRaises(Exception):
            decrypt_frame(k_host, tampered)

        # Tampering with device_id breaks AAD verification
        tampered_dev = dict(env, device_id="dev_other")
        with self.assertRaises(Exception):
            decrypt_frame(k_host, tampered_dev)

    def test_identity_persistence_and_room_pairing(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-relay-id-") as tmp:
            id_path = Path(tmp) / "relay_identity.json"
            ident1 = RelayIdentity.load_or_create(id_path)
            ident2 = RelayIdentity.load_or_create(id_path)
            self.assertEqual(ident1.device_id, ident2.device_id)
            self.assertEqual(ident1.public_key_b64, ident2.public_key_b64)
            self.assertEqual(ident1.host_secret, ident2.host_secret)
            self.assertTrue(ident1.pair_code)
            self.assertEqual(ident1.pair_code, ident2.pair_code)

            rotated = ident1.rotate_pair_code(id_path)
            ident3 = RelayIdentity.load_or_create(id_path)
            self.assertEqual(rotated, ident3.pair_code)

        rooms = RelayRoomRegistry()
        dummy_ws = object()
        rooms.register_host("dev_1", "pub_host", "sec_1", dummy_ws)
        entry = rooms.create_pair_code("dev_1", preferred_code="TEAM-8888")
        self.assertEqual(entry.code, "TEAM-8888")
        self.assertEqual(entry.expires_at, 0.0)
        # Reusable across multiple devices without consuming
        for _ in range(3):
            looked = rooms.lookup_pair_code("team8888")
            self.assertIsNotNone(looked)
            self.assertEqual(looked.device_id, "dev_1")
            self.assertEqual(looked.host_pub_b64, "pub_host")
            self.assertTrue(rooms.verify_pair_code("team-8888", "dev_1"))

        with self.assertRaises(PermissionError):
            rooms.register_host("dev_1", "pub_evil", "wrong_secret", object())

    def test_normalize_relay_host_ws_url(self):
        self.assertEqual(
            normalize_relay_host_ws_url("https://relay.example.com/"),
            "wss://relay.example.com/relay/host",
        )
        self.assertEqual(
            normalize_relay_host_ws_url("http://127.0.0.1:8766"),
            "ws://127.0.0.1:8766/relay/host",
        )
        self.assertEqual(
            normalize_relay_host_ws_url("wss://relay.example.com/relay/host"),
            "wss://relay.example.com/relay/host",
        )


class RelayBridgeE2ETest(unittest.IsolatedAsyncioTestCase):
    async def test_encrypted_rpc_and_virtual_ws_through_real_server_app(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-relay-e2e-") as tmp:
            id_path = Path(tmp) / "relay_identity.json"
            bridge = RelayBridgeClient(
                app=server.app,
                relay_url="ws://127.0.0.1:8766",
                identity_path=id_path,
                auth_token=server.config.VIBEONE_WEB_TOKEN,
            )

            cli_priv, cli_pub = generate_keypair()
            cli_id = "cli_e2e_1"
            dev_id = bridge.identity.device_id
            cli_key = derive_session_key(cli_priv, bridge.identity.public_key_b64, dev_id)

            relay_observed_envelopes: List[Dict[str, Any]] = []
            client_inbox: asyncio.Queue = asyncio.Queue()

            async def fake_relay_send_from_host(env: Dict[str, Any]) -> None:
                relay_observed_envelopes.append(env)
                await client_inbox.put(env)

            # 1. Host ready & client joins
            await bridge.handle_relay_message(
                {"type": "host_ready", "device_id": dev_id, "pair_code": "ABCD-2345", "expires_at": 9999999999},
                fake_relay_send_from_host,
            )
            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": cli_id, "public_key_b64": cli_pub, "paired": True},
                fake_relay_send_from_host,
            )

            # 2. Encrypted RPC -> /api/auth/check (must succeed via bridge internal token)
            rpc_req = {
                "ch": "rpc_req",
                "id": "r_auth",
                "method": "GET",
                "path": "/api/auth/check",
                "headers": {},
                "body_b64": "",
            }
            req_env = encrypt_frame(cli_key, rpc_req, device_id=dev_id, client_id=cli_id, seq=1)
            relay_observed_envelopes.append(req_env)
            await bridge.handle_relay_message(req_env, fake_relay_send_from_host)

            res_env = await asyncio.wait_for(client_inbox.get(), timeout=3.0)
            res_inner = decrypt_frame(cli_key, res_env)
            self.assertEqual(res_inner["ch"], "rpc_res")
            self.assertEqual(res_inner["id"], "r_auth")
            self.assertEqual(res_inner["status"], 200)
            res_body = json.loads(base64.b64decode(res_inner["body_b64"]).decode("utf-8"))
            self.assertTrue(res_body.get("ok"))

            # 3. Encrypted Virtual WebSocket -> /ws ping/pong
            ws_open_env = encrypt_frame(
                cli_key,
                {"ch": "ws_open", "sid": "w1", "path": "/ws"},
                device_id=dev_id,
                client_id=cli_id,
                seq=2,
            )
            relay_observed_envelopes.append(ws_open_env)
            await bridge.handle_relay_message(ws_open_env, fake_relay_send_from_host)

            opened = False
            for _ in range(5):
                ev = decrypt_frame(cli_key, await asyncio.wait_for(client_inbox.get(), timeout=3.0))
                if ev.get("ch") == "ws_opened" and ev.get("sid") == "w1":
                    opened = True
                    break
            self.assertTrue(opened, "Virtual WS did not emit ws_opened")

            ping_env = encrypt_frame(
                cli_key,
                {"ch": "ws_msg", "sid": "w1", "data": json.dumps({"type": "ping"})},
                device_id=dev_id,
                client_id=cli_id,
                seq=3,
            )
            relay_observed_envelopes.append(ping_env)
            await bridge.handle_relay_message(ping_env, fake_relay_send_from_host)

            got_pong = False
            for _ in range(10):
                ev = decrypt_frame(cli_key, await asyncio.wait_for(client_inbox.get(), timeout=3.0))
                if ev.get("ch") == "ws_msg" and ev.get("sid") == "w1":
                    msg_obj = json.loads(ev["data"])
                    if msg_obj.get("type") == "pong":
                        got_pong = True
                        break
            self.assertTrue(got_pong, "Virtual WS did not receive pong")

            # Cleanly close stream
            close_env = encrypt_frame(
                cli_key,
                {"ch": "ws_close", "sid": "w1", "code": 1000},
                device_id=dev_id,
                client_id=cli_id,
                seq=4,
            )
            await bridge.handle_relay_message(close_env, fake_relay_send_from_host)
            await bridge.stop()

            # 4. Zero-plaintext verification: relay never sees API paths or WS payload strings
            serialized = json.dumps(relay_observed_envelopes)
            for secret_word in ("/api/auth/check", '"ok":true', '"pong"', '"ping"'):
                self.assertNotIn(secret_word, serialized)

    async def test_unauthorized_client_receives_client_rejected(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-relay-rej-") as tmp:
            bridge = RelayBridgeClient(
                app=server.app,
                relay_url="ws://127.0.0.1:8766",
                identity_path=Path(tmp) / "relay_identity.json",
                auth_token=server.config.VIBEONE_WEB_TOKEN,
            )
            _, cli_pub = generate_keypair()
            sent: List[Dict[str, Any]] = []

            async def fake_send(msg: Dict[str, Any]) -> None:
                sent.append(msg)

            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": "cli_unauth", "public_key_b64": cli_pub, "paired": False},
                fake_send,
            )
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["type"], "client_rejected")
            self.assertEqual(sent[0]["client_id"], "cli_unauth")
            await bridge.stop()

    async def test_set_pair_code_revokes_all_previous_clients(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-relay-setcode-") as tmp:
            id_path = Path(tmp) / "relay_identity.json"
            bridge = RelayBridgeClient(
                app=server.app,
                relay_url="ws://127.0.0.1:8766",
                identity_path=id_path,
                auth_token=server.config.VIBEONE_WEB_TOKEN,
                client_store=RelayClientStore(Path(tmp) / "relay.db"),
            )
            ws_sent: List[Dict[str, Any]] = []

            class DummyWs:
                async def send(self, text: str) -> None:
                    ws_sent.append(json.loads(text))

                async def close(self) -> None:
                    pass

            bridge._active_ws = DummyWs()
            bridge.connected = True
            _, pub1 = generate_keypair()
            _, pub2 = generate_keypair()

            async def noop_send(_msg: Dict[str, Any]) -> None:
                pass

            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": "cli_a", "public_key_b64": pub1, "paired": True},
                noop_send,
            )
            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": "cli_b", "public_key_b64": pub2, "paired": True},
                noop_send,
            )
            self.assertEqual(len(bridge._client_keys), 2)

            with self.assertRaises(ValueError):
                await bridge.set_pair_code("ab")

            ok, new_code, revoked = await bridge.set_pair_code("my-team-2026")
            self.assertTrue(ok)
            self.assertEqual(new_code, "MY-TEAM-2026")
            self.assertEqual(revoked, 2)
            self.assertEqual(len(bridge._client_keys), 0)
            self.assertEqual(RelayIdentity.load_or_create(id_path).pair_code, "MY-TEAM-2026")

            rejected_ids = {m["client_id"] for m in ws_sent if m.get("type") == "client_rejected"}
            self.assertEqual(rejected_ids, {"cli_a", "cli_b"})
            pair_msgs = [m for m in ws_sent if m.get("type") == "request_pair_code"]
            self.assertEqual(len(pair_msgs), 1)
            self.assertEqual(pair_msgs[0]["pair_code"], "MY-TEAM-2026")

            # Previously paired client must now be rejected
            for row in bridge.list_clients():
                self.assertTrue(row["revoked"])
            await bridge.stop()


if __name__ == "__main__":
    unittest.main()
