"""Host-side device identity binding, QR/code pairing, trust approval, and local unbind."""

import argparse
import json
import os
import platform as platform_mod
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config
from .relay_crypto import RelayIdentity

logger = config.logger
DEFAULT_BINDING_PATH = config.BASE_DIR / ".cache" / "binding.json"
DEFAULT_HTTP_TIMEOUT = 10.0
QR_PAYLOAD_VERSION = 2
QR_PAYLOAD_TYPE = "vibeone_device_bind"

TransportFn = Callable[
    [str, str, Optional[Dict[str, Any]], Optional[Dict[str, str]], float],
    Tuple[int, Dict[str, Any]],
]


class BindingError(RuntimeError):
    """Raised when a device binding or Relay host authorization operation fails."""

    def __init__(self, message: str, *, status_code: int = 0):
        super().__init__(message)
        self.code = message
        self.status_code = int(status_code)


def normalize_relay_http_url(raw_url: str) -> str:
    """Normalize a Relay URL to an http:// or https:// origin, or '' for standalone mode."""
    s = str(raw_url or "").strip()
    if not s:
        return ""
    if s.startswith("wss://"):
        s = "https://" + s[6:]
    elif s.startswith("ws://"):
        s = "http://" + s[5:]
    elif "://" not in s:
        s = "https://" + s
    parsed = urllib.parse.urlsplit(s)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid relay_url: {raw_url!r}")
    return f"{scheme}://{parsed.netloc}"


def _detect_platform() -> str:
    return platform_mod.system().strip().lower() or sys.platform


def _default_host_name() -> str:
    try:
        name = socket.gethostname().strip()
    except OSError:
        name = ""
    return (name or "vibeone-host")[:80]


def _chmod_600(target: Any) -> None:
    try:
        os.fchmod(target, 0o600) if isinstance(target, int) else os.chmod(target, 0o600)
    except (AttributeError, OSError):
        pass


def default_http_transport(
    method: str, url: str, payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None, timeout: float = DEFAULT_HTTP_TIMEOUT,
) -> Tuple[int, Dict[str, Any]]:
    """Send a JSON HTTP request via urllib.request and return (status_code, parsed_json)."""
    req_headers: Dict[str, str] = {"Accept": "application/json", **(headers or {})}
    body_bytes: Optional[bytes] = None
    if payload is not None:
        body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = int(getattr(resp, "status", 200)), resp.read()
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = exc.read()
        except Exception:
            raw = b""
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise BindingError(f"relay_unreachable: {exc}") from exc
    if not raw:
        return status, {}
    try:
        data = json.loads(raw.decode("utf-8"))
        return status, data if isinstance(data, dict) else {"data": data}
    except Exception:
        return status, {"detail": raw.decode("utf-8", errors="replace").strip()}


class HostBindingStore:
    """Persists Host binding credentials and pending bind state in a 0600 JSON file."""

    BINDING_FIELDS = (
        "relay_url", "binding_id", "host_id", "host_pubkey",
        "account_email", "device_token", "bound_at", "status",
    )

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Dict[str, Any]:
        empty: Dict[str, Any] = {"binding": None, "pending_request": None}
        if not self.path.is_file():
            return empty
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to read host binding store (%s): %s", self.path.name, exc)
            return empty
        if not isinstance(raw, dict):
            return empty
        if "binding" in raw or "pending_request" in raw:
            b = raw.get("binding") if isinstance(raw.get("binding"), dict) else None
            p = raw.get("pending_request") if isinstance(raw.get("pending_request"), dict) else None
            return {"binding": b, "pending_request": p}
        if any(k in raw for k in ("binding_id", "host_pubkey", "device_token")):
            return {"binding": {k: raw.get(k) for k in self.BINDING_FIELDS if k in raw}, "pending_request": None}
        return empty

    def _write_state(self, state: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(state, indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent))
        try:
            _chmod_600(fd)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
            os.replace(tmp_name, self.path)
            _chmod_600(self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get_binding(self) -> Optional[Dict[str, Any]]:
        b = self.load().get("binding")
        return dict(b) if isinstance(b, dict) else None

    def save_binding(self, record: Dict[str, Any]) -> None:
        state = self.load()
        state["binding"] = {k: record.get(k) for k in self.BINDING_FIELDS}
        self._write_state(state)

    def update_binding(self, **fields: Any) -> Optional[Dict[str, Any]]:
        state = self.load()
        binding = state.get("binding")
        if not isinstance(binding, dict):
            return None
        binding.update({k: v for k, v in fields.items() if k in self.BINDING_FIELDS})
        state["binding"] = binding
        self._write_state(state)
        return dict(binding)

    def clear_binding(self) -> None:
        self._write_state({"binding": None, "pending_request": self.load().get("pending_request")})

    def get_pending_request(self) -> Optional[Dict[str, Any]]:
        p = self.load().get("pending_request")
        return dict(p) if isinstance(p, dict) else None

    def save_pending_request(self, pending: Optional[Dict[str, Any]]) -> None:
        state = self.load()
        state["pending_request"] = dict(pending) if isinstance(pending, dict) else None
        self._write_state(state)

    def clear_pending_request(self) -> None:
        self.save_pending_request(None)

    def clear_all(self) -> None:
        self._write_state({"binding": None, "pending_request": None})


class HostDeviceBinder:
    """Manages Host device binding, QR/code pairing, heartbeat, trust, and local unbind."""

    def __init__(
        self, relay_url: str = "", identity: Optional[RelayIdentity] = None,
        store: Optional[HostBindingStore] = None, transport: Optional[TransportFn] = None,
        *, identity_path: Optional[Path] = None, binding_path: Optional[Path] = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT, now_fn: Optional[Callable[[], float]] = None,
    ):
        self.relay_url = normalize_relay_http_url(relay_url)
        self.identity = identity or RelayIdentity.load_or_create(identity_path or config.RELAY_IDENTITY_PATH)
        self.store = store or HostBindingStore(binding_path or DEFAULT_BINDING_PATH)
        self._transport: TransportFn = transport or default_http_transport
        self._timeout = float(timeout)
        self._now = now_fn or time.time
        pending = self.store.get_pending_request()
        self._pending_request = pending if pending and pending.get("relay_url") == self.relay_url else None

    def _current_binding(self) -> Optional[Dict[str, Any]]:
        record = self.store.get_binding()
        return record if record and record.get("relay_url") == self.relay_url else None

    def _require_relay_enabled(self) -> None:
        if not self.relay_url:
            raise BindingError("standalone_mode")

    def _is_identity_changed(self, binding: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(binding, dict):
            return False
        stored_pubkey = str(binding.get("host_pubkey") or "")
        stored_host_id = str(binding.get("host_id") or "")
        if not stored_pubkey:
            return False
        return stored_pubkey != self.identity.public_key_b64 or (
            bool(stored_host_id) and stored_host_id != self.identity.device_id
        )

    def _post(
        self, path: str, payload: Dict[str, Any], *, bearer_token: Optional[str] = None
    ) -> Tuple[int, Dict[str, Any]]:
        self._require_relay_enabled()
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        return self._transport("POST", f"{self.relay_url}{path}", payload, headers, self._timeout)

    def _set_pending_request(self, pending: Optional[Dict[str, Any]]) -> None:
        self._pending_request = dict(pending) if isinstance(pending, dict) else None
        self.store.save_pending_request(self._pending_request)

    def _safe_pending_view(self) -> Optional[Dict[str, Any]]:
        p = self._pending_request
        if not isinstance(p, dict):
            return None
        return {k: p.get(k) for k in ("request_id", "code", "expires_at", "qr_payload")}

    def status(self) -> Dict[str, Any]:
        binding = self._current_binding()
        identity_changed = self._is_identity_changed(binding)
        enabled = bool(self.relay_url)
        if not binding:
            state, bound = ("standalone" if not enabled else "unbound"), False
        elif identity_changed:
            state, bound = "pending_verify", False
        else:
            raw_state = str(binding.get("status") or "unbound")
            has_token = bool(str(binding.get("device_token") or "").strip())
            bound = raw_state == "active" and has_token
            state = raw_state if (raw_state != "active" or has_token) else "revoked"
        return {
            "enabled": enabled, "bound": bound, "status": state, "host_id": self.identity.device_id,
            "binding_id": binding.get("binding_id") if binding else None,
            "account_email": binding.get("account_email") if binding else None,
            "relay_url": self.relay_url, "identity_changed": identity_changed,
            "pending_request": self._safe_pending_view(),
        }

    def start_bind(
        self, name: str = "", agents_summary: Optional[Any] = None,
        platform: Optional[str] = None, host_version: str = "1.0",
    ) -> Dict[str, Any]:
        self._require_relay_enabled()
        if self._pending_request is not None:
            try:
                self.cancel_bind()
            except Exception as exc:
                logger.warning("Failed to cancel previous pending bind request: %s", exc)
                self._set_pending_request(None)

        host_name = str(name or "").strip() or _default_host_name()
        status_code, data = self._post(
            "/relay/v2/devices/bind/start",
            {
                "host_id": self.identity.device_id, "host_pubkey": self.identity.public_key_b64,
                "name": host_name, "platform": str(platform or "").strip() or _detect_platform(),
                "host_version": str(host_version or "1.0"),
                "agents_summary": agents_summary if agents_summary is not None else [],
            },
        )
        if status_code != 200:
            raise BindingError(str(data.get("detail") or f"bind_start_failed:{status_code}"), status_code=status_code)

        request_id = str(data.get("request_id") or "").strip()
        code = str(data.get("code") or "").strip()
        poll_token = str(data.get("poll_token") or "").strip()
        expires_at, expires_in = data.get("expires_at"), data.get("expires_in")
        if not request_id or not code or not poll_token:
            raise BindingError("invalid_bind_start_response")

        qr_payload = json.dumps(
            {
                "v": QR_PAYLOAD_VERSION, "type": QR_PAYLOAD_TYPE, "relay": self.relay_url,
                "code": code, "host_id": self.identity.device_id, "name": host_name,
            },
            separators=(",", ":"), ensure_ascii=False,
        )
        public_fields = {
            "request_id": request_id, "code": code, "expires_at": expires_at,
            "expires_in": expires_in, "qr_payload": qr_payload,
        }
        self._set_pending_request({**public_fields, "poll_token": poll_token, "name": host_name, "relay_url": self.relay_url})
        return public_fields

    def poll_bind(self) -> Dict[str, Any]:
        self._require_relay_enabled()
        pending = self._pending_request
        if not pending:
            raise BindingError("no_pending_request")
        req_id = str(pending.get("request_id") or "")
        status_code, data = self._post(
            "/relay/v2/devices/bind/poll",
            {"request_id": req_id, "poll_token": str(pending.get("poll_token") or "")},
        )
        if status_code != 200:
            raise BindingError(str(data.get("detail") or f"bind_poll_failed:{status_code}"), status_code=status_code)

        poll_status = str(data.get("status") or "").strip().lower()
        if poll_status == "pending":
            expires_at = data.get("expires_at", pending.get("expires_at"))
            if expires_at != pending.get("expires_at"):
                updated = dict(pending)
                updated["expires_at"] = expires_at
                self._set_pending_request(updated)
            return {"status": "pending", "request_id": req_id, "expires_at": expires_at}
        if poll_status == "claimed":
            binding_id = str(data.get("binding_id") or "").strip()
            device_token = str(data.get("device_token") or "").strip()
            account_email = str(data.get("account_email") or "").strip()
            if not binding_id or not device_token:
                raise BindingError("invalid_bind_claim_response")
            self.store.save_binding({
                "relay_url": self.relay_url, "binding_id": binding_id,
                "host_id": self.identity.device_id, "host_pubkey": self.identity.public_key_b64,
                "account_email": account_email, "device_token": device_token,
                "bound_at": int(self._now()), "status": "active",
            })
            self._set_pending_request(None)
            return {"status": "claimed", "binding_id": binding_id, "account_email": account_email, "host_id": self.identity.device_id}
        if poll_status in ("expired", "cancelled"):
            self._set_pending_request(None)
            return {"status": poll_status, "request_id": req_id}
        raise BindingError(f"unexpected_poll_status:{poll_status}")

    def cancel_bind(self) -> Dict[str, Any]:
        self._require_relay_enabled()
        pending = self._pending_request
        if not pending:
            return {"ok": True, "cancelled": False}
        req_id = str(pending.get("request_id") or "")
        try:
            status_code, data = self._post(
                "/relay/v2/devices/bind/cancel",
                {"request_id": req_id, "poll_token": str(pending.get("poll_token") or "")},
            )
        finally:
            self._set_pending_request(None)
        if status_code != 200:
            raise BindingError(str(data.get("detail") or f"bind_cancel_failed:{status_code}"), status_code=status_code)
        return {"ok": bool(data.get("ok", True)), "cancelled": True, "request_id": req_id}

    def _require_active_binding(self) -> Tuple[Dict[str, Any], str]:
        self._require_relay_enabled()
        binding = self._current_binding()
        if not binding:
            raise BindingError("not_bound")
        state = str(binding.get("status") or "")
        if self._is_identity_changed(binding) or state == "pending_verify":
            raise BindingError("identity_changed")
        if state == "revoked":
            raise BindingError("revoked")
        token = str(binding.get("device_token") or "").strip()
        if state != "active" or not token:
            raise BindingError("not_bound")
        return binding, token

    def _handle_host_auth_error(self, status_code: int, data: Dict[str, Any], default_err: str) -> None:
        if status_code == 401:
            self.store.update_binding(status="revoked", device_token="")
            raise BindingError(str(data.get("detail") or "revoked"), status_code=401)
        if status_code == 409:
            self.store.update_binding(status="pending_verify")
            raise BindingError(str(data.get("detail") or "identity_changed"), status_code=409)
        raise BindingError(str(data.get("detail") or default_err), status_code=status_code)

    def heartbeat(
        self, name: Optional[str] = None, agents_summary: Optional[Any] = None, host_version: str = "1.0"
    ) -> Dict[str, Any]:
        binding, token = self._require_active_binding()
        status_code, data = self._post(
            "/relay/v2/devices/host/heartbeat",
            {
                "host_id": self.identity.device_id, "host_pubkey": self.identity.public_key_b64,
                "name": str(name or "").strip() or _default_host_name(),
                "host_version": str(host_version or "1.0"),
                "agents_summary": agents_summary if agents_summary is not None else [],
            },
            bearer_token=token,
        )
        if status_code != 200:
            self._handle_host_auth_error(status_code, data, f"heartbeat_failed:{status_code}")
        return {"ok": bool(data.get("ok", True)), "binding_id": data.get("binding_id") or binding.get("binding_id"), "status": str(data.get("status") or "active")}

    def trust_client(self, session_id: str) -> Dict[str, Any]:
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id is required")
        binding, token = self._require_active_binding()
        status_code, data = self._post("/relay/v2/devices/host/trust", {"session_id": sid}, bearer_token=token)
        if status_code != 200:
            self._handle_host_auth_error(status_code, data, f"trust_failed:{status_code}")
        return {
            "ok": bool(data.get("ok", True)), "binding_id": data.get("binding_id") or binding.get("binding_id"),
            "session_id": data.get("session_id") or sid, "trusted": bool(data.get("trusted", True)),
        }

    def unbind_local(self, notify_relay: bool = True) -> Dict[str, Any]:
        binding = self._current_binding()
        binding_id = binding.get("binding_id") if binding else None
        token = str(binding.get("device_token") or "").strip() if binding else ""
        self._pending_request = None
        self.store.clear_all()
        relay_notified = False
        if notify_relay and self.relay_url and token:
            try:
                status_code, _ = self._post("/relay/v2/devices/host/unbind", {}, bearer_token=token)
                relay_notified = status_code == 200
            except Exception as exc:
                logger.warning("Best-effort relay unbind notification failed: %s", exc)
        return {"ok": True, "unbound": True, "binding_id": binding_id, "relay_notified": relay_notified}


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m vibeone.device_binding", description="Manage VibeOne Host device binding.")
    parser.add_argument("--relay-url", default=config.VIBEONE_RELAY_URL)
    parser.add_argument("--identity-path", default=str(config.RELAY_IDENTITY_PATH))
    parser.add_argument("--binding-path", default=str(DEFAULT_BINDING_PATH))
    sub = parser.add_subparsers(dest="command", required=True)
    p_bind = sub.add_parser("bind", help="Start binding and poll until claimed or expired")
    p_bind.add_argument("--name", default="")
    p_bind.add_argument("--host-version", default="1.0")
    p_bind.add_argument("--interval", type=float, default=2.0)
    sub.add_parser("status", help="Show safe binding status")
    sub.add_parser("trust", help="Approve a remote client session").add_argument("session_id")
    sub.add_parser("unbind", help="Unbind this host locally").add_argument("--local-only", action="store_true")
    return parser


def main(
    argv: Optional[List[str]] = None, *, transport: Optional[TransportFn] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    args = _build_cli_parser().parse_args(argv)
    try:
        binder = HostDeviceBinder(
            relay_url=args.relay_url, identity_path=Path(args.identity_path),
            binding_path=Path(args.binding_path), transport=transport,
        )
        if args.command in ("status", "trust", "unbind"):
            res = (
                binder.status() if args.command == "status"
                else binder.trust_client(args.session_id) if args.command == "trust"
                else binder.unbind_local(notify_relay=not args.local_only)
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        started = binder.start_bind(name=args.name, host_version=args.host_version)
        print(f"Auth code: {started['code']}\nExpires at: {started.get('expires_at')}\nQR payload: {started['qr_payload']}")
        interval = max(0.2, float(args.interval))
        try:
            while True:
                polled = binder.poll_bind()
                if polled.get("status") in ("claimed", "expired", "cancelled"):
                    print(json.dumps(polled, indent=2, ensure_ascii=False))
                    return 0 if polled.get("status") == "claimed" else 1
                sleep_fn(interval)
        except KeyboardInterrupt:
            try:
                binder.cancel_bind()
            except Exception:
                pass
            print("Bind cancelled.", file=sys.stderr)
            return 130
    except (BindingError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
