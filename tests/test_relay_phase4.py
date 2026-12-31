"""Phase 4 tests: chunked RPC framing, SQLite client revocation, and zero-content relay push."""

import asyncio
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse
from vibeone.relay_asgi import invoke_asgi_http
from vibeone.relay_chunks import RpcRequestAssembler, split_rpc_response_frames
from vibeone.relay_client import RelayBridgeClient
from vibeone.relay_crypto import decrypt_frame, derive_session_key, encrypt_frame, generate_keypair
from vibeone.relay_store import RelayClientStore


class RelayPhase4Test(unittest.IsolatedAsyncioTestCase):
    def test_chunked_response_split_and_request_assembler(self):
        payload = bytes(range(256)) * 400  # 102,400 bytes
        frames = split_rpc_response_frames("r_big", 200, {"content-type": "image/png"}, payload, chunk_size=32768)
        self.assertEqual(frames[0]["ch"], "rpc_res_start")
        self.assertEqual(frames[-1]["ch"], "rpc_res_end")
        chunk_frames = [f for f in frames if f["ch"] == "rpc_res_chunk"]
        self.assertEqual(len(chunk_frames), 4)
        rebuilt = b"".join(base64.b64decode(f["data_b64"]) for f in chunk_frames)
        self.assertEqual(rebuilt, payload)

        assembler = RpcRequestAssembler(max_body_bytes=200_000)
        assembler.start("cli_1", {"id": "u1", "method": "POST", "path": "/api/upload", "total_bytes": len(payload), "total_chunks": 2})
        assembler.add_chunk("cli_1", {"id": "u1", "idx": 0, "data_b64": base64.b64encode(payload[:50000]).decode("ascii")})
        assembler.add_chunk("cli_1", {"id": "u1", "idx": 1, "data_b64": base64.b64encode(payload[50000:]).decode("ascii")})
        done = assembler.finish("cli_1", {"id": "u1"})
        self.assertIsNotNone(done)
        self.assertEqual(done["body_bytes"], payload)

        with self.assertRaises(ValueError):
            assembler.start("cli_1", {"id": "u_over", "total_bytes": 999_999, "total_chunks": 1})

    async def test_chunked_rpc_roundtrip_and_instant_client_revocation(self):
        echo_app = FastAPI()

        @echo_app.post("/echo-bin")
        async def echo_bin(request: Request):
            raw = await request.body()
            return Response(content=raw, media_type="application/octet-stream")

        with tempfile.TemporaryDirectory(prefix="vibeone-p4-") as tmp:
            tmp_path = Path(tmp)
            store = RelayClientStore(tmp_path / "relay.db")
            bridge = RelayBridgeClient(
                app=echo_app,
                relay_url="ws://127.0.0.1:8766",
                identity_path=tmp_path / "id.json",
                auth_token="tok",
                client_store=store,
                chunk_bytes=4096,
            )
            cli_priv, cli_pub = generate_keypair()
            cli_id = "cli_chunk_1"
            dev_id = bridge.identity.device_id
            cli_key = derive_session_key(cli_priv, bridge.identity.public_key_b64, dev_id)
            inbox: asyncio.Queue = asyncio.Queue()

            async def send_fn(env: Dict[str, Any]) -> None:
                await inbox.put(env)

            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": cli_id, "public_key_b64": cli_pub, "paired": True},
                send_fn,
            )

            # Send 12KB payload in 3 chunked frames -> receive chunked response
            big_data = b"VIBEONE_IMG_DATA" * 768  # 12,288 bytes
            seq = 1
            await bridge.handle_relay_message(
                encrypt_frame(
                    cli_key,
                    {"ch": "rpc_req_start", "id": "c1", "method": "POST", "path": "/echo-bin", "total_bytes": len(big_data), "total_chunks": 3},
                    device_id=dev_id, client_id=cli_id, seq=seq,
                ),
                send_fn,
            )
            for idx in range(3):
                seq += 1
                part = big_data[idx * 4096 : (idx + 1) * 4096]
                await bridge.handle_relay_message(
                    encrypt_frame(
                        cli_key,
                        {"ch": "rpc_req_chunk", "id": "c1", "idx": idx, "data_b64": base64.b64encode(part).decode("ascii")},
                        device_id=dev_id, client_id=cli_id, seq=seq,
                    ),
                    send_fn,
                )
            seq += 1
            await bridge.handle_relay_message(
                encrypt_frame(cli_key, {"ch": "rpc_req_end", "id": "c1", "total_chunks": 3}, device_id=dev_id, client_id=cli_id, seq=seq),
                send_fn,
            )

            received_chunks: Dict[int, bytes] = {}
            got_end = False
            for _ in range(10):
                inner = decrypt_frame(cli_key, await asyncio.wait_for(inbox.get(), timeout=3.0))
                if inner["ch"] == "rpc_res_chunk":
                    received_chunks[inner["idx"]] = base64.b64decode(inner["data_b64"])
                elif inner["ch"] == "rpc_res_end":
                    got_end = True
                    break
            self.assertTrue(got_end)
            self.assertEqual(b"".join(received_chunks[i] for i in sorted(received_chunks)), big_data)

            # Revoke client -> immediately drops active key and blocks re-join
            self.assertTrue(await bridge.revoke_client(cli_id))
            listed = bridge.list_clients()
            self.assertEqual(len(listed), 1)
            self.assertTrue(listed[0]["revoked"])
            self.assertFalse(listed[0]["online"])

            await bridge.handle_relay_message(
                {"type": "client_joined", "client_id": cli_id, "public_key_b64": cli_pub, "paired": True},
                send_fn,
            )
            self.assertNotIn(cli_id, bridge._client_keys)

            # Purge revoked clients removes them from SQLite
            self.assertEqual(store.purge_revoked_clients(), 1)
            self.assertEqual(bridge.list_clients(), [])

    async def test_invoke_asgi_http_does_not_prematurely_disconnect_streaming_responses(self):
        """Regression: Starlette 1.x BaseHTTPMiddleware cancels FileResponse if receive() returns disconnect early."""
        app = FastAPI()

        @app.middleware("http")
        async def sec_headers(request: Request, call_next):
            resp = await call_next(request)
            resp.headers["X-Test"] = "1"
            return resp

        with tempfile.TemporaryDirectory(prefix="vibeone-asgi-") as tmp:
            img_path = Path(tmp) / "sample.png"
            payload = b"\x89PNG\r\n\x1a\n" + (b"ABCD1234" * 4096)
            img_path.write_bytes(payload)

            @app.get("/uploads/sample.png")
            async def get_sample():
                return FileResponse(img_path, media_type="image/png")

            status, headers, body = await invoke_asgi_http(
                app,
                method="GET",
                path="/uploads/sample.png",
                relay_internal=True,
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("content-type"), "image/png")
            self.assertEqual(body, payload)

        # Also simulate Starlette 1.x concurrent disconnect listener during response streaming
        async def starlette1_style_app(scope, receive, send):
            first = await receive()
            assert first["type"] == "http.request"
            cancelled = False

            async def watch_disconnect():
                nonlocal cancelled
                msg = await receive()
                if msg.get("type") == "http.disconnect":
                    cancelled = True

            watcher = asyncio.create_task(watch_disconnect())
            try:
                await send({
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"image/png")],
                })
                await asyncio.sleep(0.01)
                if not cancelled:
                    await send({"type": "http.response.body", "body": b"FULL_PNG_BYTES", "more_body": False})
                else:
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
            finally:
                await asyncio.wait_for(watcher, timeout=1.0)

        status, _, body = await invoke_asgi_http(
            starlette1_style_app,
            method="GET",
            path="/uploads/sim.png",
            relay_internal=True,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"FULL_PNG_BYTES")


if __name__ == "__main__":
    unittest.main()
