"""Host-side checks for ephemeral account connections, separate from paired clients."""
from urllib.parse import urlsplit

from . import config
from .device_binding import DEFAULT_BINDING_PATH, HostBindingStore, normalize_relay_http_url
from .relay_crypto import derive_session_key


def load_bound_device_token(host_id: str) -> str:
    try:
        binding = HostBindingStore(DEFAULT_BINDING_PATH).get_binding()
    except Exception:
        return ""
    if not binding or str(binding.get("host_id") or "").strip() != str(host_id or "").strip():
        return ""
    return str(binding.get("device_token") or "").strip()


class AccountChannel:
    def __init__(self, bridge):
        self.bridge = bridge
        self.store = HostBindingStore(DEFAULT_BINDING_PATH)
        self.sessions = {}

    def active(self, binding_id):
        record = self.store.get_binding() or {}
        identity = self.bridge.identity
        origin = normalize_relay_http_url(self.bridge.relay_url)
        allowed_origins = {origin}
        if urlsplit(origin).hostname in ("localhost", "127.0.0.1", "::1"):
            # A co-located Relay also serves the browser via its configured public origin.
            public = normalize_relay_http_url(config.VIBEONE_RELAY_PUBLIC_URL)
            if public.startswith("https://"):
                allowed_origins.add(public)
        return bool(binding_id and record.get("binding_id") == binding_id
                    and record.get("device_token") and record.get("status") == "active"
                    and record.get("host_id") == identity.device_id
                    and record.get("host_pubkey") == identity.public_key_b64
                    and record.get("relay_url") in allowed_origins)

    def allowed(self, cid):
        return not cid.startswith("acct_") or self.active(self.sessions.get(cid))

    async def join(self, msg, send):
        cid = str(msg.get("client_id") or "")
        binding = str(msg.get("binding_id") or "")
        identity = self.bridge.identity
        accepted = False
        if cid.startswith("acct_") and self.active(binding) and cid not in self.sessions:
            try:
                key = derive_session_key(identity.private_key, str(msg.get("public_key_b64") or ""),
                                         identity.device_id)
            except (TypeError, ValueError):
                pass
            else:
                self.sessions[cid] = binding
                self.bridge._client_keys[cid] = key
                accepted = True
        await send(dict(type="account_ready", client_id=cid, ok=accepted))

    def forget(self, cid):
        self.sessions.pop(cid, None)
        self.bridge._client_seq.pop(cid, None)
        self.bridge._client_keys.pop(cid, None)
        self.bridge._rpc_assembler.clear_client(cid)

    def clear(self):
        for cid in list(self.sessions):
            self.forget(cid)
