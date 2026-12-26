"""Tests for Muse v1 Interface 6: POST /api/muse/v1/outbound (host side)."""

import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI

from vibeone import config
from vibeone.engines.muse import MuseEngineManager
from vibeone.muse_store import MuseStore, generate_api_key
from vibeone.relay_asgi import invoke_asgi_http
from vibeone.routes.muse import build_muse_router
from vibeone.store import SessionStore

_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _DummyPush:
    def __init__(self):
        self.calls: List[Dict[str, Any]] = []

    async def send_notification(self, **kwargs):
        self.calls.append(kwargs)


class TestMuseOutboundHost(unittest.TestCase):
    def setUp(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_uploads = config.UPLOADS_DIR
        config.UPLOADS_DIR = Path(self._tmp.name) / "uploads"
        config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

        self.db_path = Path(self._tmp.name) / "vibeone.db"
        self.store = SessionStore(self.db_path)
        self.muse_store = MuseStore(self.db_path)
        self.api_key, self.api_key_hash = generate_api_key()
        self.muse_store.set_api_key_hash(self.api_key_hash)
        self.push = _DummyPush()

        self.mgr = MuseEngineManager(
            config.ensure_general_workdir(),
            self.store,
            push=self.push,
            muse_store=self.muse_store,
        )
        self.app = FastAPI()
        router, _ = build_muse_router(get_muse_manager=lambda: self.mgr)
        self.app.include_router(router)
        self.auth_headers = {"authorization": f"Bearer {self.api_key}"}

    def tearDown(self):
        config.UPLOADS_DIR = self._orig_uploads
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

    def test_acceptance_flow_thread_key_idempotency_history_and_signal(self):
        # Record initial signal version
        st, _, sig0 = self._req("GET", "/api/muse/v1/signal")
        self.assertEqual(st, 200)
        v0 = json.loads(sig0)["version"]

        # 1. First outbound with thread_key creates thread with title
        payload1 = {
            "idempotency_key": "jav-daily-2026-12-27",
            "thread_key": "jav-daily",
            "title": "每日推荐\n副标题",
            "content": "## 今日三部\n\n① 作品A\n② 作品B\n③ 作品C",
            "metadata": {"source": "cron", "kind": "jav_daily_rec", "date": "2026-12-27"},
            "notify": True,
        }
        st, _, raw1 = self._req("POST", "/api/muse/v1/outbound", headers=self.auth_headers, json_body=payload1)
        self.assertEqual(st, 201)
        res1 = json.loads(raw1)
        self.assertTrue(res1["ok"])
        self.assertFalse(res1["deduplicated"])
        self.assertTrue(res1["message_id"].startswith("msg_"))
        self.assertTrue(res1["thread_id"].startswith("thread_"))
        self.assertTrue(res1["created_at"].endswith("Z"))
        tid = res1["thread_id"]

        sess = self.store.get_session(tid)
        self.assertIsNotNone(sess)
        self.assertEqual(sess["title"], "每日推荐 副标题")
        items = self.store.load_items(tid)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["type"], "assistant")
        self.assertIn("② 作品B", items[0]["text"])
        # Push fired once
        self._run(asyncio.sleep(0))
        self.assertEqual(len(self.push.calls), 1)

        # 2. Same idempotency_key + same content -> 200 deduplicated=True, no second item/push
        st, _, raw2 = self._req("POST", "/api/muse/v1/outbound", headers=self.auth_headers, json_body=payload1)
        self.assertEqual(st, 200)
        res2 = json.loads(raw2)
        self.assertTrue(res2["deduplicated"])
        self.assertEqual(res2["message_id"], res1["message_id"])
        self.assertEqual(res2["thread_id"], tid)
        self.assertEqual(res2["created_at"], res1["created_at"])
        self.assertEqual(len(self.store.load_items(tid)), 1)
        self.assertEqual(len(self.push.calls), 1)

        # Same idempotency_key + different content -> 409 conflict
        st, _, raw_conf = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={**payload1, "content": "修改后的正文"},
        )
        self.assertEqual(st, 409)
        self.assertEqual(json.loads(raw_conf)["error"]["code"], "conflict")

        # 3. Different idempotency_key + same thread_key -> same thread_id, title NOT overwritten
        st, _, raw3 = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={
                "idempotency_key": "jav-daily-2026-12-28",
                "thread_key": "jav-daily",
                "title": "不应覆盖原标题",
                "content": "第二天推荐",
                "notify": False,
            },
        )
        self.assertEqual(st, 201)
        res3 = json.loads(raw3)
        self.assertEqual(res3["thread_id"], tid)
        self.assertFalse(res3["deduplicated"])
        self.assertEqual(self.store.get_session(tid)["title"], "每日推荐 副标题")
        self.assertEqual(len(self.store.load_items(tid)), 2)
        self._run(asyncio.sleep(0))
        self.assertEqual(len(self.push.calls), 1)  # notify=False did not trigger push

        # 4. Signal version unchanged and pending/claim returns empty
        st, _, sig1 = self._req("GET", "/api/muse/v1/signal")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(sig1)["version"], v0)

        st, _, claim0 = self._req(
            "POST", "/api/muse/v1/pending/claim", headers=self.auth_headers, json_body={"limit": 5}
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(claim0)["messages"], [])

        # 5. User replies in that thread -> Muse claim includes outbound messages in history
        send_res = self._run(self.mgr.send_prompt("②想看", sid=tid))
        self.assertEqual(send_res["version"], v0 + 1)
        st, _, claim1 = self._req(
            "POST", "/api/muse/v1/pending/claim", headers=self.auth_headers, json_body={"limit": 5}
        )
        self.assertEqual(st, 200)
        msgs = json.loads(claim1)["messages"]
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["content"], "②想看")
        hist = msgs[0]["history"]
        self.assertEqual(len(hist), 2)
        self.assertEqual([h["role"] for h in hist], ["assistant", "assistant"])
        self.assertIn("② 作品B", hist[0]["content"])
        self.assertEqual(hist[1]["content"], "第二天推荐")

    def test_attachments_and_direct_thread_id_and_anonymous_thread(self):
        # 6. Base64 image attachment stored and attached to assistant item
        b64 = base64.b64encode(_TINY_PNG).decode("ascii")
        st, _, raw = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={
                "idempotency_key": "att-1",
                "title": "带图推荐",
                "content": "看封面",
                "attachments": [
                    {"filename": "cover.png", "mime_type": "image/png", "data_base64": b64}
                ],
                "notify": False,
            },
        )
        self.assertEqual(st, 201)
        res = json.loads(raw)
        tid = res["thread_id"]
        items = self.store.load_items(tid)
        self.assertEqual(len(items), 1)
        imgs = items[0].get("images") or []
        self.assertEqual(len(imgs), 1)
        self.assertTrue(imgs[0]["url"].startswith("/uploads/"))
        self.assertEqual(imgs[0]["orig_name"], "cover.png")
        saved_file = config.UPLOADS_DIR / imgs[0]["filename"]
        self.assertTrue(saved_file.is_file())
        self.assertEqual(saved_file.read_bytes(), _TINY_PNG)

        # Direct thread_id appends to existing thread
        st, _, raw2 = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={
                "idempotency_key": "att-2",
                "thread_id": tid,
                "content": "补充一条",
                "notify": False,
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(json.loads(raw2)["thread_id"], tid)
        self.assertEqual(len(self.store.load_items(tid)), 2)

    def test_auth_not_found_and_validation_errors(self):
        # 7. Missing / wrong key -> 401
        st, _, body = self._req(
            "POST",
            "/api/muse/v1/outbound",
            json_body={"idempotency_key": "k1", "content": "hi"},
        )
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(body)["error"]["code"], "unauthorized")

        st, _, _ = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers={"authorization": "Bearer bad-key"},
            json_body={"idempotency_key": "k1", "content": "hi"},
        )
        self.assertEqual(st, 401)

        # Non-existent thread_id -> 404
        st, _, body = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={"idempotency_key": "k-404", "thread_id": "thread_does_not_exist", "content": "hi"},
        )
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(body)["error"]["code"], "not_found")

        # Both thread_key and thread_id -> 422
        st, _, body = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={
                "idempotency_key": "k-both",
                "thread_key": "tk",
                "thread_id": "tid",
                "content": "hi",
            },
        )
        self.assertEqual(st, 422)
        self.assertEqual(json.loads(body)["error"]["code"], "validation")

        # Invalid attachment mime / data: prefix / invalid base64 -> 422
        for bad_att in (
            {"filename": "a.gif", "mime_type": "image/gif", "data_base64": base64.b64encode(_TINY_PNG).decode()},
            {"filename": "a.png", "mime_type": "image/png", "data_base64": "data:image/png;base64,AAAA"},
            {"filename": "a.png", "mime_type": "image/png", "data_base64": "not!!!base64"},
        ):
            st, _, _ = self._req(
                "POST",
                "/api/muse/v1/outbound",
                headers=self.auth_headers,
                json_body={"idempotency_key": "k-att-bad", "content": "hi", "attachments": [bad_att]},
            )
            self.assertEqual(st, 422)

        # Metadata > 4KB -> 422
        st, _, _ = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={"idempotency_key": "k-meta", "content": "hi", "metadata": {"blob": "x" * 4500}},
        )
        self.assertEqual(st, 422)

    def test_inline_attachment_placeholders_and_clean_history(self):
        b64 = base64.b64encode(_TINY_PNG).decode("ascii")
        st, _, raw = self._req(
            "POST",
            "/api/muse/v1/outbound",
            headers=self.auth_headers,
            json_body={
                "idempotency_key": "inline-1",
                "thread_key": "inline-thread",
                "title": "图文混排",
                "content": (
                    "### ① 第一部\n![封面1](attachment:cover1.png)\n\n"
                    "### ② 第二部\n![封面2](attachment:1)"
                ),
                "attachments": [
                    {"filename": "cover1.png", "mime_type": "image/png", "data_base64": b64},
                    {"filename": "cover2.png", "mime_type": "image/png", "data_base64": b64},
                    {"filename": "extra.png", "mime_type": "image/png", "data_base64": b64},
                ],
                "notify": False,
            },
        )
        self.assertEqual(st, 201)
        tid = json.loads(raw)["thread_id"]
        items = self.store.load_items(tid)
        self.assertEqual(len(items), 1)
        # Referenced attachments are rewritten into Markdown text and excluded from top images
        self.assertIn("![封面1](/uploads/", items[0]["text"])
        self.assertIn("![封面2](/uploads/", items[0]["text"])
        self.assertNotIn("attachment:", items[0]["text"])
        top_imgs = items[0].get("images") or []
        self.assertEqual(len(top_imgs), 1)
        self.assertEqual(top_imgs[0]["orig_name"], "extra.png")

        # History returned to Muse keeps original attachment: placeholders
        self._run(self.mgr.send_prompt("①想看", sid=tid))
        st, _, claim_raw = self._req(
            "POST", "/api/muse/v1/pending/claim", headers=self.auth_headers, json_body={"limit": 1}
        )
        self.assertEqual(st, 200)
        hist = json.loads(claim_raw)["messages"][0]["history"]
        self.assertIn("attachment:cover1.png", hist[0]["content"])
        self.assertNotIn("/uploads/", hist[0]["content"])


if __name__ == "__main__":
    unittest.main()
