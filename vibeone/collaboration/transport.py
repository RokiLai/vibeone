"""Request/reply over the existing authenticated host socket. No browser RPC access."""
import asyncio
import json
import time
import uuid

from ..device_binding import DEFAULT_BINDING_PATH, HostBindingStore, normalize_relay_http_url
from ..relay_crypto import decrypt_frame, derive_session_key, encrypt_frame


class PeerTransport:
    def __init__(self, app, handler):
        self.app = app
        self.handler = handler
        self.pending = {}
        self.bindings = HostBindingStore(DEFAULT_BINDING_PATH)

    def identity(self):
        bridge = getattr(self.app.state, "relay_bridge", None)
        binding = self.bindings.get_binding() or {}
        if (not bridge or not bridge.connected or binding.get("status") != "active"
                or binding.get("host_pubkey") != bridge.identity.public_key_b64
                or binding.get("host_id") != bridge.identity.device_id
                or binding.get("relay_url") != normalize_relay_http_url(bridge.relay_url)):
            raise ConnectionError("Device not bound")
        return bridge, binding

    @staticmethod
    def key(identity, public, source, target):
        return derive_session_key(identity.private_key, public, f"collab-v1/{source}/{target}")

    async def send(self, peer, body):
        bridge, binding = self.identity()
        source = binding["binding_id"]
        msg = dict(type="collab", token=binding["device_token"])
        if peer:
            target = peer["binding_id"]
            key = self.key(bridge.identity, peer["host_pubkey"], source, target)
            frame = encrypt_frame(key, dict(body, sent=time.time()), device_id=target,
                                  client_id=source, seq=1)
            msg.update(to=target, frame=frame)
        else:
            msg["rid"] = body["rid"]
        await bridge._active_ws.send(json.dumps(msg))

    async def request(self, peer=None, **body):
        rid = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[rid] = (peer, future)
        try:
            await self.send(peer, dict(body, rid=rid))
            return await asyncio.wait_for(future, 8)
        except Exception as exc:
            raise ConnectionError("Peer unavailable") from exc
        finally:
            self.pending.pop(rid, None)

    async def receive(self, msg):
        try:
            bridge, binding = self.identity()
            target = binding["binding_id"]
            if msg.get("to") != target:
                return
            if "peers" in msg:
                peer, future = self.pending.get(msg.get("rid"), (None, None))
                if peer is None and future and not future.done():
                    future.set_result(msg["peers"])
                return
            source = msg["source"]
            peer = dict(binding_id=source, host_pubkey=msg["public"])
            key = self.key(bridge.identity, peer["host_pubkey"], source, target)
            data = decrypt_frame(key, msg["frame"])
            if abs(time.time() - data["sent"]) > 60:
                return
            rid = data["rid"]
            if "reply" in data:
                expected, future = self.pending.get(rid, (None, None))
                if (expected and expected["binding_id"] == source
                        and expected["host_pubkey"] == peer["host_pubkey"] and not future.done()):
                    future.set_result(data["reply"])
                return
            result = self.handler(target, peer, data)
            await self.send(peer, dict(rid=rid, reply=result))
        except Exception:
            # A malformed peer frame must never disconnect the host socket.
            return
