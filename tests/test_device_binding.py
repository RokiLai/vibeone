import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from vibeone.device_binding import (
    BindingError,
    HostBindingStore,
    HostDeviceBinder,
    main as cli_main,
    normalize_relay_http_url,
)
from vibeone.relay_crypto import RelayIdentity
from vibeone.store import SessionStore


class FakeRelayTransport:
    """In-memory programmable transport recording all outbound HTTP calls."""

    def __init__(self, responder):
        self.responder = responder
        self.calls: List[Dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        payload: Optional[Dict[str, Any]],
        headers: Optional[Dict[str, str]],
        timeout: float,
    ) -> Tuple[int, Dict[str, Any]]:
        call = {"method": method, "url": url, "payload": payload, "headers": dict(headers or {}), "timeout": timeout}
        self.calls.append(call)
        return self.responder(call)


class DeviceBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vibeone-bind-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.identity_path = self.root / "relay_identity.json"
        self.binding_path = self.root / "binding.json"
        self.identity = RelayIdentity.load_or_create(self.identity_path, device_id="dev_host_01")
        self.store = HostBindingStore(self.binding_path)

    def _seed_active_binding(self, binding_id: str = "bind_1", token: str = "dtok_secret_1") -> None:
        self.store.save_binding({
            "relay_url": "https://relay.example.com",
            "binding_id": binding_id,
            "host_id": self.identity.device_id,
            "host_pubkey": self.identity.public_key_b64,
            "account_email": "alice@example.com",
            "device_token": token,
            "bound_at": 1700000000,
            "status": "active",
        })

    def _assert_no_secrets(self, obj: Dict[str, Any], secret_values: List[str]) -> None:
        serialized = json.dumps(obj, ensure_ascii=False)
        for secret in secret_values:
            if secret:
                self.assertNotIn(secret, serialized)
        self.assertNotIn("device_token", serialized)
        self.assertNotIn("poll_token", serialized)

    def test_relay_change_never_forwards_stored_credentials(self):
        self._seed_active_binding()
        self.store.save_pending_request({"relay_url": "https://relay.example.com",
                                         "request_id": "test", "poll_token": "test"})
        transport = FakeRelayTransport(lambda call: (200, {}))
        binder = HostDeviceBinder("https://other.example.com", self.identity, self.store, transport)
        self.assertFalse(binder.status()["bound"])
        self.assertIsNone(binder.status()["pending_request"])
        for action in (binder.heartbeat, lambda: binder.trust_client("session"), binder.poll_bind):
            with self.assertRaises(BindingError):
                action()
        self.assertFalse(binder.cancel_bind()["cancelled"])
        self.assertFalse(binder.unbind_local()["relay_notified"])
        self.assertFalse(transport.calls)

    def test_url_normalization(self):
        self.assertEqual(normalize_relay_http_url(""), "")
        self.assertEqual(normalize_relay_http_url("   "), "")
        self.assertEqual(normalize_relay_http_url("wss://relay.example.com/relay/host"), "https://relay.example.com")
        self.assertEqual(normalize_relay_http_url("ws://127.0.0.1:8765/relay/host/"), "http://127.0.0.1:8765")
        self.assertEqual(normalize_relay_http_url("https://relay.example.com:8443/x"), "https://relay.example.com:8443")
        with self.assertRaises(ValueError):
            normalize_relay_http_url("ftp://relay.example.com")

    def test_standalone_mode_makes_zero_http_calls(self):
        transport = FakeRelayTransport(lambda c: (_ for _ in ()).throw(AssertionError(f"Unexpected call: {c}")))
        binder = HostDeviceBinder(relay_url="", identity=self.identity, store=self.store, transport=transport)

        st = binder.status()
        self.assertFalse(st["enabled"])
        self.assertFalse(st["bound"])
        self.assertEqual(st["status"], "standalone")
        self.assertEqual(st["host_id"], self.identity.device_id)
        self.assertFalse(st["identity_changed"])
        self.assertIsNone(st["pending_request"])

        for fn in (
            lambda: binder.start_bind(name="My Mac"),
            binder.poll_bind,
            binder.cancel_bind,
            binder.heartbeat,
            lambda: binder.trust_client("sess_1"),
        ):
            with self.assertRaises(BindingError) as ctx:
                fn()
            self.assertEqual(str(ctx.exception), "standalone_mode")

        res = binder.unbind_local(notify_relay=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["relay_notified"])
        self.assertEqual(len(transport.calls), 0)

    def test_full_bind_flow_hides_secrets_and_sets_mode_0600(self):
        poll_responses = [
            (200, {"status": "pending", "expires_at": 1700000300}),
            (200, {
                "status": "claimed",
                "binding_id": "bind_abc",
                "account_email": "alice@example.com",
                "device_token": "dtok_super_secret_123",
            }),
        ]

        def responder(call: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
            if call["url"].endswith("/relay/v2/devices/bind/start"):
                return 200, {
                    "request_id": "req_001", "code": "ABCD-EFGH",
                    "poll_token": "ptok_secret_999", "expires_at": 1700000300, "expires_in": 300,
                }
            if call["url"].endswith("/relay/v2/devices/bind/poll"):
                return poll_responses.pop(0)
            raise AssertionError(f"Unexpected URL: {call['url']}")

        transport = FakeRelayTransport(responder)
        binder = HostDeviceBinder(
            relay_url="wss://relay.example.com/relay/host",
            identity=self.identity, store=self.store, transport=transport, now_fn=lambda: 1700000050.0,
        )

        started = binder.start_bind(name="Studio Mac", agents_summary=[{"id": "agy"}], platform="darwin", host_version="2.1")
        self.assertEqual(started["request_id"], "req_001")
        self.assertEqual(started["code"], "ABCD-EFGH")
        self.assertEqual(started["expires_in"], 300)
        self._assert_no_secrets(started, ["ptok_secret_999"])
        self.assertEqual(json.loads(started["qr_payload"]), {
            "v": 2, "type": "vibeone_device_bind", "relay": "https://relay.example.com",
            "code": "ABCD-EFGH", "host_id": self.identity.device_id, "name": "Studio Mac",
        })
        self.assertEqual(transport.calls[0]["payload"]["host_pubkey"], self.identity.public_key_b64)

        st_pending = binder.status()
        self.assertFalse(st_pending["bound"])
        self.assertEqual(st_pending["pending_request"]["code"], "ABCD-EFGH")
        self._assert_no_secrets(st_pending, ["ptok_secret_999"])

        self.assertEqual(binder.poll_bind()["status"], "pending")
        polled2 = binder.poll_bind()
        self.assertEqual(polled2["status"], "claimed")
        self.assertEqual(polled2["binding_id"], "bind_abc")
        self._assert_no_secrets(polled2, ["dtok_super_secret_123", "ptok_secret_999"])

        st_bound = binder.status()
        self.assertTrue(st_bound["enabled"])
        self.assertTrue(st_bound["bound"])
        self.assertEqual(st_bound["status"], "active")
        self.assertEqual(st_bound["binding_id"], "bind_abc")
        self.assertEqual(st_bound["account_email"], "alice@example.com")
        self.assertFalse(st_bound["identity_changed"])
        self.assertIsNone(st_bound["pending_request"])
        self._assert_no_secrets(st_bound, ["dtok_super_secret_123", "ptok_secret_999"])

        self.assertEqual(stat.S_IMODE(os.stat(self.binding_path).st_mode), 0o600)
        self.assertEqual(self.store.get_binding()["device_token"], "dtok_super_secret_123")
        self.assertEqual(self.store.get_binding()["bound_at"], 1700000050)

    def test_cancel_refresh_and_expired_poll_invalidate_pending_request(self):
        counter = {"n": 0}

        def responder(call: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
            if call["url"].endswith("/relay/v2/devices/bind/start"):
                counter["n"] += 1
                idx = counter["n"]
                return 200, {
                    "request_id": f"req_{idx}", "code": f"CODE-000{idx}",
                    "poll_token": f"ptok_{idx}", "expires_at": 1700000300 + idx, "expires_in": 300,
                }
            if call["url"].endswith("/relay/v2/devices/bind/cancel"):
                return 200, {"ok": True}
            if call["url"].endswith("/relay/v2/devices/bind/poll"):
                return 200, {"status": "expired"}
            raise AssertionError(f"Unexpected URL: {call['url']}")

        transport = FakeRelayTransport(responder)
        binder = HostDeviceBinder("https://relay.example.com", self.identity, self.store, transport)

        self.assertEqual(binder.start_bind(name="Host A")["request_id"], "req_1")
        # Refresh cancels prior request before starting the new one.
        self.assertEqual(binder.start_bind(name="Host A")["request_id"], "req_2")
        self.assertEqual([c["url"].rsplit("/", 1)[-1] for c in transport.calls], ["start", "cancel", "start"])
        self.assertEqual(transport.calls[1]["payload"], {"request_id": "req_1", "poll_token": "ptok_1"})

        cancelled = binder.cancel_bind()
        self.assertTrue(cancelled["ok"] and cancelled["cancelled"])
        self.assertIsNone(binder.status()["pending_request"])
        with self.assertRaises(BindingError) as ctx_none:
            binder.poll_bind()
        self.assertEqual(str(ctx_none.exception), "no_pending_request")

        self.assertEqual(binder.start_bind(name="Host A")["request_id"], "req_3")
        self.assertEqual(binder.poll_bind()["status"], "expired")
        self.assertIsNone(binder.status()["pending_request"])
        self.assertIsNone(self.store.get_pending_request())

    def test_reinstall_identity_change_blocks_heartbeat_and_trust(self):
        self._seed_active_binding("bind_old", "dtok_stale_token")
        reinstalled = RelayIdentity.generate(device_id=self.identity.device_id)
        self.assertNotEqual(reinstalled.public_key_b64, self.identity.public_key_b64)

        transport = FakeRelayTransport(lambda c: (_ for _ in ()).throw(AssertionError("Must not send stale token")))
        binder = HostDeviceBinder("https://relay.example.com", reinstalled, self.store, transport)

        st = binder.status()
        self.assertTrue(st["identity_changed"])
        self.assertFalse(st["bound"])
        self.assertEqual(st["status"], "pending_verify")

        with self.assertRaises(BindingError) as ctx_hb:
            binder.heartbeat(name="Reinstalled Mac")
        self.assertEqual(str(ctx_hb.exception), "identity_changed")

        with self.assertRaises(BindingError) as ctx_trust:
            binder.trust_client("sess_xyz")
        self.assertEqual(str(ctx_trust.exception), "identity_changed")
        self.assertEqual(len(transport.calls), 0)

    def test_heartbeat_active_409_pending_verify_and_401_revocation(self):
        self._seed_active_binding("bind_live", "dtok_live_1")

        t_ok = FakeRelayTransport(lambda c: (200, {"ok": True, "binding_id": "bind_live", "status": "active"}))
        res_ok = HostDeviceBinder("https://relay.example.com", self.identity, self.store, t_ok).heartbeat(name="Mac")
        self.assertEqual(res_ok, {"ok": True, "binding_id": "bind_live", "status": "active"})
        self.assertEqual(t_ok.calls[0]["headers"]["Authorization"], "Bearer dtok_live_1")

        t_409 = FakeRelayTransport(lambda c: (409, {"detail": "identity_changed"}))
        binder_409 = HostDeviceBinder("https://relay.example.com", self.identity, self.store, t_409)
        with self.assertRaises(BindingError) as ctx_409:
            binder_409.heartbeat(name="Mac")
        self.assertEqual(ctx_409.exception.status_code, 409)
        self.assertEqual(self.store.get_binding()["status"], "pending_verify")
        self.assertEqual(binder_409.status()["status"], "pending_verify")

        self.store.update_binding(status="active", device_token="dtok_revoked_token")
        t_401 = FakeRelayTransport(lambda c: (401, {"detail": "revoked"}))
        binder_401 = HostDeviceBinder("https://relay.example.com", self.identity, self.store, t_401)
        with self.assertRaises(BindingError) as ctx_401:
            binder_401.heartbeat(name="Mac")
        self.assertEqual(str(ctx_401.exception), "revoked")
        self.assertEqual(ctx_401.exception.status_code, 401)

        saved = self.store.get_binding()
        self.assertEqual(saved["status"], "revoked")
        self.assertEqual(saved["device_token"], "")
        st = binder_401.status()
        self.assertFalse(st["bound"])
        self.assertEqual(st["status"], "revoked")
        self._assert_no_secrets(st, ["dtok_revoked_token"])

    def test_trust_client_sends_session_id_with_bearer_token(self):
        self._seed_active_binding("bind_trust_1", "dtok_trust_secret")
        transport = FakeRelayTransport(
            lambda c: (200, {"ok": True, "binding_id": "bind_trust_1", "session_id": c["payload"]["session_id"], "trusted": True})
        )
        binder = HostDeviceBinder("https://relay.example.com", self.identity, self.store, transport)

        res = binder.trust_client("login_sess_42")
        self.assertEqual(res, {"ok": True, "binding_id": "bind_trust_1", "session_id": "login_sess_42", "trusted": True})
        call = transport.calls[0]
        self.assertEqual(call["url"], "https://relay.example.com/relay/v2/devices/host/trust")
        self.assertEqual(call["headers"]["Authorization"], "Bearer dtok_trust_secret")
        self.assertEqual(call["payload"], {"session_id": "login_sess_42"})

    def test_unbind_local_offline_clears_credential_and_preserves_local_data(self):
        session_store = SessionStore(self.root / "local_vibeone.db")
        self.addCleanup(session_store._conn.close)
        workdir = self.root / "project_workspace"
        workdir.mkdir()
        local_file = workdir / "important.txt"
        local_file.write_text("keep-me-safe\n", encoding="utf-8")
        session_store.upsert_session("sess_local_1", str(workdir), "Important Task", touch=True)

        self._seed_active_binding("bind_offline_1", "dtok_must_be_cleared")
        transport = FakeRelayTransport(lambda c: (_ for _ in ()).throw(BindingError("relay_unreachable")))
        binder = HostDeviceBinder("https://relay.example.com", self.identity, self.store, transport)

        res = binder.unbind_local(notify_relay=True)
        self.assertEqual(res, {"ok": True, "unbound": True, "binding_id": "bind_offline_1", "relay_notified": False})
        self.assertEqual(transport.calls[0]["url"], "https://relay.example.com/relay/v2/devices/host/unbind")
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer dtok_must_be_cleared")

        self.assertIsNone(self.store.get_binding())
        self.assertNotIn("dtok_must_be_cleared", self.binding_path.read_text(encoding="utf-8"))
        self.assertFalse(binder.status()["bound"])

        self.assertEqual([r["session_id"] for r in session_store.list_sessions()], ["sess_local_1"])
        self.assertEqual(local_file.read_text(encoding="utf-8"), "keep-me-safe\n")
        self.assertTrue(self.identity_path.is_file())

    def test_cli_status_bind_trust_unbind(self):
        poll_state = {"calls": 0}

        def responder(call: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
            url = call["url"]
            if url.endswith("/bind/start"):
                return 200, {
                    "request_id": "req_cli", "code": "CLI1-2345",
                    "poll_token": "ptok_cli_secret", "expires_at": 1700000900, "expires_in": 300,
                }
            if url.endswith("/bind/poll"):
                poll_state["calls"] += 1
                if poll_state["calls"] == 1:
                    return 200, {"status": "pending", "expires_at": 1700000900}
                return 200, {
                    "status": "claimed", "binding_id": "bind_cli_1",
                    "account_email": "cli@example.com", "device_token": "dtok_cli_secret",
                }
            if url.endswith("/host/trust"):
                return 200, {"ok": True, "binding_id": "bind_cli_1", "session_id": call["payload"]["session_id"], "trusted": True}
            if url.endswith("/host/unbind"):
                return 200, {"ok": True, "binding_id": "bind_cli_1"}
            raise AssertionError(f"Unexpected URL: {url}")

        transport = FakeRelayTransport(responder)
        base = ["--relay-url", "https://relay.example.com", "--identity-path", str(self.identity_path), "--binding-path", str(self.binding_path)]

        out_bind = io.StringIO()
        with redirect_stdout(out_bind):
            rc = cli_main(base + ["bind", "--name", "CLI Host", "--interval", "0.2"], transport=transport, sleep_fn=lambda _: None)
        self.assertEqual(rc, 0)
        self.assertIn("CLI1-2345", out_bind.getvalue())
        self.assertNotIn("ptok_cli_secret", out_bind.getvalue())
        self.assertNotIn("dtok_cli_secret", out_bind.getvalue())

        out_status = io.StringIO()
        with redirect_stdout(out_status):
            rc = cli_main(base + ["status"], transport=transport)
        self.assertEqual(rc, 0)
        parsed = json.loads(out_status.getvalue())
        self.assertTrue(parsed["bound"])
        self._assert_no_secrets(parsed, ["dtok_cli_secret", "ptok_cli_secret"])

        out_trust = io.StringIO()
        with redirect_stdout(out_trust):
            rc = cli_main(base + ["trust", "sess_cli_9"], transport=transport)
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_trust.getvalue())["trusted"])

        out_unbind = io.StringIO()
        with redirect_stdout(out_unbind):
            rc = cli_main(base + ["unbind"], transport=transport)
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out_unbind.getvalue())["relay_notified"])

    def test_cli_bind_ctrl_c_cancels_pending_request(self):
        def responder(call: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
            if call["url"].endswith("/bind/start"):
                return 200, {
                    "request_id": "req_int", "code": "INT1-2345",
                    "poll_token": "ptok_int", "expires_at": 1700000900, "expires_in": 300,
                }
            if call["url"].endswith("/bind/poll"):
                return 200, {"status": "pending", "expires_at": 1700000900}
            if call["url"].endswith("/bind/cancel"):
                return 200, {"ok": True}
            raise AssertionError(f"Unexpected URL: {call['url']}")

        transport = FakeRelayTransport(responder)
        base = ["--relay-url", "https://relay.example.com", "--identity-path", str(self.identity_path), "--binding-path", str(self.binding_path)]

        def raise_interrupt(_: float) -> None:
            raise KeyboardInterrupt()

        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            rc = cli_main(base + ["bind", "--interval", "0.2"], transport=transport, sleep_fn=raise_interrupt)
        self.assertEqual(rc, 130)
        self.assertEqual([c["url"].rsplit("/", 1)[-1] for c in transport.calls], ["start", "poll", "cancel"])
        self.assertIsNone(self.store.get_pending_request())


if __name__ == "__main__":
    unittest.main()
