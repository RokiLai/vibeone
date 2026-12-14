"""Tests for Muse v1 reverse-pull store, engine, HTTP routes, and relay bridge."""

import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from fastapi import FastAPI

from vibeone import config
from vibeone.engines.muse import MuseEngineManager
from vibeone.muse_relay import handle_muse_http_request
from vibeone.muse_store import MuseStore, generate_api_key
from vibeone.relay_asgi import invoke_asgi_http
from vibeone.routes.muse import build_muse_router
from vibeone.store import SessionStore


class TestMuseV1Protocol(unittest.TestCase):
    def setUp(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "vibeone.db"
        self.store = SessionStore(self.db_path)
        self.muse_store = MuseStore(self.db_path)
        self.api_key, self.api_key_hash = generate_api_key()
        self.muse_store.set_api_key_hash(self.api_key_hash)

        self.mgr = MuseEngineManager(
            config.ensure_general_workdir(),
            self.store,
            muse_store=self.muse_store,
        )
        self.app = FastAPI()
        router, _ = build_muse_router(get_muse_manager=lambda: self.mgr)
        self.app.include_router(router)
        self.auth_headers = {"authorization": f"Bearer {self.api_key}"}

    def tearDown(self):
        self.muse_store.close()
        self._tmp.cleanup()
        self._loop.close()
        asyncio.set_event_loop(None)

    def _run(self, coro):
        return self._loop.run_until_complete(coro)

    def _req(
        self,
        method: str,
        path: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        hdrs = dict(headers or {})
        body = b""
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("content-type", "application/json")
        return self._run(
            invoke_asgi_http(self.app, method, path, headers=hdrs, body=body, auth_token="")
        )

    def test_health_and_signal_unauthenticated_and_auth_enforcement(self):
        st, _, body = self._req("GET", "/api/muse/v1/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"ok": True, "version": 0})

        st, _, body = self._req("GET", "/api/muse/v1/signal")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"version": 0})

        st, _, body = self._req("POST", "/api/muse/v1/pending/claim", json_body={"limit": 1})
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(body)["error"]["code"], "unauthorized")

        st, _, _ = self._req(
            "POST",
            "/api/muse/v1/pending/claim",
            headers={"authorization": "Bearer wrong-key"},
            json_body={"limit": 1},
        )
        self.assertEqual(st, 401)

    def test_claim_serial_per_thread_progress_reply_idempotency_and_version(self):
        sid = self._run(self.mgr.reset_session(broadcast_all=False))
        res1 = self._run(self.mgr.send_prompt("第一条问题", sid=sid))
        res2 = self._run(self.mgr.send_prompt("第二条问题", sid=sid))
        self.assertEqual(res1["version"], 1)
        self.assertEqual(res2["version"], 2)

        st, _, body = self._req(
            "POST", "/api/muse/v1/pending/claim", headers=self.auth_headers, json_body={"limit": 5}
        )
        self.assertEqual(st, 200)
        msgs = json.loads(body)["messages"]
        self.assertEqual(len(msgs), 1)
        m1 = msgs[0]
        self.assertEqual(m1["content"], "第一条问题")
        self.assertEqual(m1["thread_id"], sid)
        self.assertEqual(m1["history"], [])
        self.assertTrue(m1["created_at"].endswith("Z"))

        # Typing indicator updates live status without incrementing version or writing items
        st, _, body = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/typing",
            headers=self.auth_headers,
            json_body={"claim_id": m1["claim_id"], "content": "正在组织语言…"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertEqual(self.mgr.get_signal_version(), 2)
        self.assertEqual(self.mgr.get_snapshot(sid=sid)["typing_text"], "正在组织语言…")

        # Wrong claim_id on typing -> 409
        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/typing",
            headers=self.auth_headers,
            json_body={"claim_id": "claim_wrong"},
        )
        self.assertEqual(st, 409)

        st, _, body = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/progress",
            headers=self.auth_headers,
            json_body={"claim_id": m1["claim_id"], "content": "正在检索记忆…"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertEqual(self.mgr.get_signal_version(), 2)

        # Typing indicator updates live status without incrementing version or writing items
        st, _, body = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/typing",
            headers=self.auth_headers,
            json_body={"claim_id": m1["claim_id"], "content": "正在组织语言…"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertEqual(self.mgr.get_signal_version(), 2)
        self.assertEqual(self.mgr.get_snapshot(sid=sid)["typing_text"], "正在组织语言…")

        # Wrong claim_id on typing -> 409
        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/typing",
            headers=self.auth_headers,
            json_body={"claim_id": "claim_wrong"},
        )
        self.assertEqual(st, 409)

        st, _, body = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/progress",
            headers=self.auth_headers,
            json_body={"claim_id": "claim_wrong", "content": "x"},
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(body)["error"]["code"], "conflict")

        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/reply",
            headers=self.auth_headers,
            json_body={
                "claim_id": m1["claim_id"],
                "status": "done",
                "content": "这是第一条回复",
                "title": "VibeOne 会话隔离与标题",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(self.mgr.get_signal_version(), 2)
        self.assertEqual(self.store.get_session(sid)["title"], "VibeOne 会话隔离与标题")

        # Idempotent duplicate reply with same claim_id -> 200, no duplicate assistant item
        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/reply",
            headers=self.auth_headers,
            json_body={"claim_id": m1["claim_id"], "status": "done", "content": "这是第一条回复"},
        )
        self.assertEqual(st, 200)
        all_items = self.store.load_items(sid)
        assistant_items = [it for it in all_items if it.get("type") == "assistant"]
        thought_items = [it for it in all_items if it.get("type") == "thought"]
        self.assertEqual(len(assistant_items), 1)
        self.assertEqual(assistant_items[0]["text"], "这是第一条回复")
        self.assertEqual([it["text"] for it in thought_items], ["正在检索记忆…"])

        # Reply to already done message with different claim_id -> 409
        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{m1['id']}/reply",
            headers=self.auth_headers,
            json_body={"claim_id": "claim_other", "status": "done", "content": "override"},
        )
        self.assertEqual(st, 409)

        # Second message in same thread becomes claimable with history
        st, _, body = self._req(
            "POST", "/api/muse/v1/pending/claim", headers=self.auth_headers, json_body={"limit": 5}
        )
        self.assertEqual(st, 200)
        msgs2 = json.loads(body)["messages"]
        self.assertEqual(len(msgs2), 1)
        m2 = msgs2[0]
        self.assertEqual(m2["content"], "第二条问题")
        self.assertEqual([h["role"] for h in m2["history"]], ["user", "assistant"])
        self.assertEqual(m2["history"][1]["content"], "这是第一条回复")

        # Second reply with a different title must NOT overwrite the established title
        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{m2['id']}/reply",
            headers=self.auth_headers,
            json_body={
                "claim_id": m2["claim_id"],
                "status": "done",
                "content": "第二条回复",
                "title": "不应该覆盖的新标题",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(self.store.get_session(sid)["title"], "VibeOne 会话隔离与标题")

        # Verify list_sessions matches /api/sessions contract (cwd, active_session_id, include_archived)
        listed = self._run(
            self.mgr.list_sessions(active_session_id=sid, include_archived=True, force_refresh=True)
        )
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["session_id"], sid)
        self.assertEqual(listed[0]["cwd"], config.ensure_general_workdir())
        self.assertTrue(listed[0]["is_current"])
        self.assertFalse(listed[0]["is_archived"])

        # Persistence across restart
        reopened = MuseStore(self.db_path)
        try:
            self.assertEqual(reopened.get_signal_version(), 2)
        finally:
            reopened.close()

    def test_lease_expiration_and_reclaim(self):
        rec, ver = self.muse_store.enqueue_message(
            thread_id="thread_lease", user_item_id="u1", assistant_item_id="a1", content="hello", now=1000.0
        )
        self.assertEqual(ver, 1)
        c1 = self.muse_store.claim_pending(limit=1, lease_seconds=1800, now=1001.0)
        old_claim_id = c1[0]["claim_id"]
        self.assertEqual(self.muse_store.claim_pending(limit=1, lease_seconds=1800, now=2000.0), [])
        c2 = self.muse_store.claim_pending(limit=1, lease_seconds=1800, now=2900.0)
        self.assertEqual(len(c2), 1)
        self.assertEqual(c2[0]["id"], rec["id"])
        self.assertNotEqual(c2[0]["claim_id"], old_claim_id)

        st, _, _ = self._req(
            "POST",
            f"/api/muse/v1/messages/{rec['id']}/reply",
            headers=self.auth_headers,
            json_body={"claim_id": old_claim_id, "status": "done", "content": "stale"},
        )
        self.assertEqual(st, 409)

    def test_validation_and_not_found_errors(self):
        st, _, body = self._req(
            "POST", "/api/muse/v1/pending/claim", headers=self.auth_headers, json_body={"limit": 10}
        )
        self.assertEqual(st, 422)
        self.assertEqual(json.loads(body)["error"]["code"], "validation")

        st, _, body = self._req(
            "POST",
            "/api/muse/v1/messages/msg_missing/reply",
            headers=self.auth_headers,
            json_body={"claim_id": "c1", "status": "done", "content": "hi"},
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(body)["error"]["code"], "not_found")

    def test_attachment_download_and_relay_bridge_security(self):
        fname = f"test_muse_{self._tmp.name.split('/')[-1]}.png"
        fpath = config.UPLOADS_DIR / fname
        fpath.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        try:
            sid = self._run(self.mgr.reset_session(broadcast_all=False))
            self._run(
                self.mgr.send_prompt(
                    "看图",
                    images=[{"filename": fname, "orig_name": "shot.png", "url": f"/uploads/{fname}"}],
                    sid=sid,
                )
            )
            st, _, body = self._req(
                "POST",
                "/api/muse/v1/pending/claim",
                headers={
                    **self.auth_headers,
                    "x-forwarded-host": "vibeone.rokilai.online",
                    "x-forwarded-proto": "https",
                },
                json_body={"limit": 1},
            )
            self.assertEqual(st, 200)
            atts = json.loads(body)["messages"][0]["attachments"]
            self.assertEqual(len(atts), 1)
            self.assertTrue(
                atts[0]["download_url"].startswith("https://vibeone.rokilai.online/api/muse/v1/attachments/")
            )
            att_id = atts[0]["id"]

            st_noauth, _, _ = self._req("GET", f"/api/muse/v1/attachments/{att_id}")
            self.assertEqual(st_noauth, 401)
            st_ok, _, dl_body = self._req("GET", f"/api/muse/v1/attachments/{att_id}", headers=self.auth_headers)
            self.assertEqual(st_ok, 200)
            self.assertEqual(dl_body, b"\x89PNG\r\n\x1a\nfake")
        finally:
            fpath.unlink(missing_ok=True)

        sent = []

        async def _send(obj):
            sent.append(obj)

        self._run(
            handle_muse_http_request(
                self.app,
                {"req_id": "r1", "method": "GET", "path": "/api/profiles", "headers": {}, "body_b64": ""},
                _send,
            )
        )
        self.assertEqual(sent[0]["status"], 404)

        self._run(
            handle_muse_http_request(
                self.app,
                {
                    "req_id": "r2",
                    "method": "POST",
                    "path": "/api/muse/v1/pending/claim",
                    "headers": {"content-type": "application/json"},
                    "body_b64": base64.b64encode(b'{"limit":1}').decode("ascii"),
                },
                _send,
            )
        )
        self.assertEqual(sent[1]["status"], 401)
        decoded = json.loads(base64.b64decode(sent[1]["body_b64"]).decode("utf-8"))
        self.assertEqual(decoded["error"]["code"], "unauthorized")


if __name__ == "__main__":
    unittest.main()
