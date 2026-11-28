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

        rooms = RelayRoomRegistry(pair_ttl_seconds=120)
        dummy_ws = object()
        rooms.register_host("dev_1", "pub_host", "sec_1", dummy_ws)
        entry = rooms.create_pair_code("dev_1")
        looked = rooms.lookup_pair_code(entry.code.replace("-", "").lower())
        self.assertIsNotNone(looked)
        self.assertEqual(looked.device_id, "dev_1")
        self.assertEqual(looked.host_pub_b64, "pub_host")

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
                {"type": "client_joined", "client_id": cli_id, "public_key_b64": cli_pub},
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


if __name__ == "__main__":
    unittest.main()
