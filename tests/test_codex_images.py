import asyncio
import base64
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-token")

from vibeone import CodexAppServerManager, SessionStore, config  # noqa: E402


_BASE_DIR = Path(__file__).resolve().parent.parent
_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc````\x00\x00"
    b"\x00\x05\x00\x01\xa5\xf6E@\x00\x00\x00\x00IEND\xaeB`\x82"
)
_PNG_1X1_B64 = base64.b64encode(_PNG_1X1).decode("ascii")


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    if os.path.isfile(jsc):
        return jsc
    return shutil.which("jsc") or ""


class CodexImageSupportTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.uploads_dir = self.root / "uploads"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self._uploads_patch = patch.object(config, "UPLOADS_DIR", self.uploads_dir)
        self._uploads_patch.start()
        self.store = SessionStore(self.root / "test.db")
        self.mgr = CodexAppServerManager(str(self.root), self.store, profile="codex")
        self.mgr.connected = True
        self.mgr.session_id = "thr_img_1"
        rt = self.mgr._get_or_create_runtime("thr_img_1", workdir=str(self.root), title="Image Test")
        rt.loaded_in_acp = True
        self.mgr.broadcast = AsyncMock()
        self.mgr.broadcast_status = AsyncMock()

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._uploads_patch.stop()
        self._tmp.cleanup()

    def test_image_generation_saved_path_and_base64_persistence(self) -> None:
        gen_file = self.root / "gen_saved.png"
        gen_file.write_bytes(_PNG_1X1)

        ui_saved = self.mgr._convert_codex_item_to_ui(
            {
                "type": "imageGeneration",
                "id": "exec-saved-1",
                "status": "completed",
                "savedPath": str(gen_file),
                "result": _PNG_1X1_B64,
            }
        )
        self.assertIsNotNone(ui_saved)
        self.assertEqual(ui_saved["type"], "assistant")
        self.assertEqual(ui_saved["kind"], "image_generation")
        self.assertEqual(ui_saved["status"], "completed")
        self.assertEqual(len(ui_saved["images"]), 1)
        self.assertTrue(ui_saved["images"][0]["url"].startswith("/api/fs/file/raw?path="))
        self.assertNotIn("result", ui_saved)
        self.assertNotIn(_PNG_1X1_B64, json.dumps(ui_saved))

        ui_b64 = self.mgr._convert_codex_item_to_ui(
            {
                "type": "imageGeneration",
                "id": "exec-b64-1",
                "status": "completed",
                "savedPath": str(self.root / "missing.png"),
                "result": _PNG_1X1_B64,
            }
        )
        self.assertIsNotNone(ui_b64)
        img_entry = ui_b64["images"][0]
        self.assertTrue(img_entry["url"].startswith("/uploads/codex_gen_"))
        self.assertTrue((self.uploads_dir / img_entry["filename"]).is_file())
        self.assertEqual((self.uploads_dir / img_entry["filename"]).read_bytes(), _PNG_1X1)
        self.store.upsert_item("thr_img_1", ui_b64)
        self.assertIn(img_entry["filename"], self.store.get_referenced_upload_filenames())

        ui_prog = self.mgr._convert_codex_item_to_ui(
            {"type": "imageGeneration", "id": "exec-prog", "status": "inProgress", "result": ""}
        )
        self.assertEqual(ui_prog["kind"], "image_generation")
        self.assertEqual(ui_prog["status"], "in_progress")
        self.assertEqual(ui_prog["images"], [])

        ui_fail = self.mgr._convert_codex_item_to_ui(
            {
                "type": "imageGeneration",
                "id": "exec-fail",
                "status": "failed",
                "failure": {"message": "Content policy blocked"},
                "result": "",
            }
        )
        self.assertEqual(ui_fail["status"], "failed")
        self.assertEqual(ui_fail["text"], "Content policy blocked")

        turns_items = self.mgr._convert_codex_turns_to_items(
            [
                {
                    "startedAt": 1700000000,
                    "items": [
                        {"type": "imageGeneration", "id": "ig1", "status": "completed", "savedPath": str(gen_file), "result": ""}
                    ],
                }
            ]
        )
        self.assertEqual(len(turns_items), 1)
        self.assertEqual(turns_items[0]["kind"], "image_generation")

    def test_user_message_local_and_upload_images(self) -> None:
        ext_img = self.root / "photo 1.jpg"
        ext_img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 10)
        up_img = self.uploads_dir / "uploaded.png"
        up_img.write_bytes(_PNG_1X1)

        ui_user = self.mgr._convert_codex_item_to_ui(
            {
                "type": "userMessage",
                "id": "u_img_1",
                "content": [
                    {"type": "text", "text": "看这两张图"},
                    {"type": "localImage", "path": f"file://{ext_img}"},
                    {"type": "localImage", "path": str(up_img)},
                    {"type": "image", "url": f"data:image/png;base64,{_PNG_1X1_B64}"},
                ],
            }
        )
        self.assertEqual(ui_user["text"], "看这两张图")
        self.assertEqual(len(ui_user["images"]), 3)
        self.assertTrue(ui_user["images"][0]["url"].startswith("/api/fs/file/raw?path="))
        self.assertEqual(ui_user["images"][1]["url"], "/uploads/uploaded.png")
        self.assertEqual(ui_user["images"][1]["filename"], "uploaded.png")
        self.assertTrue(ui_user["images"][2]["url"].startswith("/uploads/codex_gen_"))

    async def test_live_image_generation_notifications_and_pure_image_turn(self) -> None:
        gen_file = self.root / "live.png"
        gen_file.write_bytes(_PNG_1X1)

        async def fake_send_request(method, params, timeout=None):
            if method == "turn/start":
                async def _emit():
                    await self.mgr._handle_codex_notification(
                        "item/started",
                        {"threadId": "thr_img_1", "item": {"id": "ig_live", "type": "imageGeneration", "status": "inProgress", "result": ""}},
                    )
                    await self.mgr._handle_codex_notification(
                        "item/completed",
                        {"threadId": "thr_img_1", "item": {"id": "ig_live", "type": "imageGeneration", "status": "completed", "savedPath": str(gen_file), "result": _PNG_1X1_B64}},
                    )
                    await self.mgr._handle_codex_notification(
                        "turn/completed",
                        {"threadId": "thr_img_1", "turn": {"id": "turn_1", "status": "completed"}},
                    )

                asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(_emit()))
                return {"turn": {"id": "turn_1"}}
            return {}

        self.mgr._send_request = AsyncMock(side_effect=fake_send_request)
        push_bodies = []
        self.mgr._schedule_push_if_unseen = lambda sid, title="", body="", tag="": push_bodies.append(body)

        await self.mgr._run_prompt_turn("thr_img_1", "画一张示意图")
        rt = self.mgr._runtimes["thr_img_1"]
        self.assertEqual(len(rt.items), 1)
        self.assertEqual(rt.items[0]["id"], "asst_ig_live")
        self.assertEqual(rt.items[0]["kind"], "image_generation")
        self.assertEqual(rt.items[0]["status"], "completed")
        self.assertEqual(len(rt.items[0]["images"]), 1)
        self.assertFalse(any(it.get("type") == "error" for it in rt.items))
        self.assertEqual(push_bodies, ["[已生成图片]"])

    async def test_sync_backfills_mid_history_image_and_preserves_local_user_images(self) -> None:
        sid = "thr_backfill"
        self.store.upsert_session(sid, str(self.root), "Backfill", updated_at=100.0, touch=True, profile="codex")
        local_user_imgs = [{"url": "/uploads/keep_me.png", "filename": "keep_me.png"}]
        local_items = [
            {"id": "user_1", "type": "user", "text": "已有图片", "images": local_user_imgs, "ts": 100.0},
            {"id": "asst_1", "type": "assistant", "text": "收到", "ts": 101.0},
            {"id": "user_2", "type": "user", "text": "你能展示图片吗", "images": [], "ts": 102.0},
            {"id": "asst_2", "type": "assistant", "text": "我做一张示意图。", "ts": 103.0},
            {"id": "asst_3", "type": "assistant", "text": "左边是外壳，右边是布局。", "ts": 104.0},
            {"id": "user_3", "type": "user", "text": "后续追问", "images": [], "ts": 105.0},
        ]
        self.store.replace_session_items(sid, local_items)
        rt = self.mgr._get_or_create_runtime(sid, workdir=str(self.root), title="Backfill")
        rt.loaded_in_acp = True
        rt.items = self.store.load_items(sid)
        rt.items_by_id = {it["id"]: it for it in rt.items}

        gen_file = self.root / "backfill.png"
        gen_file.write_bytes(_PNG_1X1)
        replay_user_img = self.root / "replay_user.jpg"
        replay_user_img.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 6)

        async def fake_start() -> None:
            return None

        async def fake_send_request(method, params, timeout=None):
            if method == "thread/resume":
                return {
                    "thread": {
                        "id": sid,
                        "turns": [
                            {
                                "startedAt": 100,
                                "items": [
                                    {"type": "userMessage", "id": "r_u1", "content": [{"type": "text", "text": "已有图片"}, {"type": "localImage", "path": str(replay_user_img)}]},
                                    {"type": "agentMessage", "id": "r_a1", "text": "收到"},
                                ],
                            },
                            {
                                "startedAt": 102,
                                "items": [
                                    {"type": "userMessage", "id": "r_u2", "content": [{"type": "text", "text": "你能展示图片吗"}, {"type": "localImage", "path": str(replay_user_img)}]},
                                    {"type": "agentMessage", "id": "r_a2", "text": "我做一张示意图。"},
                                    {"type": "imageGeneration", "id": "r_ig1", "status": "completed", "savedPath": str(gen_file), "result": ""},
                                    {"type": "agentMessage", "id": "r_a3", "text": "左边是外壳，右边是布局。"},
                                ],
                            },
                            {
                                "startedAt": 105,
                                "items": [
                                    {"type": "userMessage", "id": "r_u3", "content": [{"type": "text", "text": "后续追问"}]},
                                ],
                            },
                        ],
                    }
                }
            return {}

        self.mgr.start = fake_start  # type: ignore[method-assign]
        self.mgr._send_request = fake_send_request  # type: ignore[method-assign]

        res = await self.mgr.sync_session_history(sid, force=True)
        self.assertTrue(res["synced"])
        self.assertEqual(res["added"], 2)

        loaded = self.store.load_items(sid)
        self.assertEqual(len(loaded), 7)
        # Existing non-empty local user images are preserved intact
        self.assertEqual(loaded[0]["images"], local_user_imgs)
        # Empty local user_2 images backfilled from replay
        self.assertEqual(len(loaded[2]["images"]), 1)
        self.assertTrue(loaded[2]["images"][0]["url"].startswith("/api/fs/file/raw?path="))
        # Mid-history imageGeneration inserted between asst_2 and asst_3
        self.assertEqual(loaded[4]["id"], "asst_r_ig1")
        self.assertEqual(loaded[4]["kind"], "image_generation")
        self.assertEqual(loaded[5]["id"], "asst_3")
        self.assertTrue(
            any(call.args[0].get("type") == "snapshot" for call in self.mgr.broadcast.call_args_list)
        )

    def test_frontend_markdown_image_rewrite_snapshot_helpers_and_line_limits(self) -> None:
        touched = [
            "vibeone/engines/codex_parts/items.py",
            "vibeone/engines/codex_parts/protocol.py",
            "vibeone/engines/codex_parts/turns.py",
            "vibeone/engines/codex_parts/lifecycle.py",
            "vibeone/engines/acp_parts/history.py",
            "static/app-chat-helpers.js",
            "static/app-chat-markdown.js",
            "static/app-chat-render.js",
            "static/app-websocket.js",
            "static/app-image-viewer.js",
            "static/app-i18n-dict.js",
            "tests/test_codex_images.py",
            "tests/test_frontend_resilience.py",
        ]
        for rel in touched:
            lines = (_BASE_DIR / rel).read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 500, f"{rel} exceeded 500 lines ({len(lines)})")

        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        md_src = (_BASE_DIR / "static" / "app-chat-markdown.js").read_text(encoding="utf-8")
        helpers_src = (_BASE_DIR / "static" / "app-chat-helpers.js").read_text(encoding="utf-8")
        harness = r"""
        const window = globalThis;
        class URLSearchParams {
          constructor(init = {}) { this._pairs = Object.entries(init).map(([k, v]) => [k, String(v)]); }
          set(k, v) { const idx = this._pairs.findIndex(([pk]) => pk === k); if (idx >= 0) this._pairs[idx][1] = String(v); else this._pairs.push([k, String(v)]); }
          toString() { return this._pairs.map(([k, v]) => encodeURIComponent(k) + '=' + encodeURIComponent(v)).join('&'); }
        }
        const state = { currentWorkdir: '/tmp/proj', currentProfile: 'codex', currentSessionId: 's1', items: [], itemsById: new Map(), pendingPermissions: new Map(), queuedPrompts: [] };
        const els = { chatScroll: { addEventListener() {}, scrollHeight: 0, clientHeight: 0, scrollTop: 0 }, chatList: { addEventListener() {}, children: [] }, btnScrollBottom: { addEventListener() {}, classList: { toggle() {}, add() {} } }, permissionBar: { classList: { toggle() {}, add() {} } }, permissionList: {}, queueBar: { classList: { toggle() {}, add() {} } }, queueList: {}, queueCount: {}, btnQueueRun: { classList: { toggle() {}, add() {} } }, btnQueueClear: { addEventListener() {} }, btnQueueRun2: null };
        els.btnQueueRun = { addEventListener() {}, classList: { toggle() {}, add() {} } };
        const makeImg = (src) => {
          const attrs = { src };
          const cls = new Set();
          return {
            tagName: 'IMG',
            classList: { add: (...xs) => xs.forEach((x) => cls.add(x)), has: (x) => cls.has(x) },
            getAttribute: (k) => (k in attrs ? attrs[k] : null),
            setAttribute: (k, v) => { attrs[k] = String(v); },
          };
        };
        """ + "\n" + md_src + "\n" + helpers_src + "\n" + r"""
        const imgs = [
          makeImg('/Users/roki/pic.png'),
          makeImg('file:///tmp/my%20pic.jpg'),
          makeImg('./sub/fig.webp'),
          makeImg('https://example.com/a.png'),
          makeImg('data:image/png;base64,AAA'),
          makeImg('/uploads/u1.png'),
          makeImg('/api/fs/file/raw?path=%2Ftmp%2Fx.png'),
        ];
        decorateMarkdownImages({ querySelectorAll: () => imgs });
        const out = imgs.map((im) => im.getAttribute('src'));
        if (!out[0].startsWith('/api/fs/file/raw?path=%2FUsers%2Froki%2Fpic.png')) throw new Error('abs rewrite failed: ' + out[0]);
        if (!out[1].startsWith('/api/fs/file/raw?path=%2Ftmp%2Fmy%20pic.jpg')) throw new Error('file:// rewrite failed: ' + out[1]);
        if (!out[2].startsWith('/api/fs/file/raw?path=.%2Fsub%2Ffig.webp')) throw new Error('rel rewrite failed: ' + out[2]);
        if (out[3] !== 'https://example.com/a.png') throw new Error('https altered: ' + out[3]);
        if (out[4] !== 'data:image/png;base64,AAA') throw new Error('data altered: ' + out[4]);
        if (out[5] !== '/uploads/u1.png') throw new Error('uploads altered: ' + out[5]);
        if (out[6] !== '/api/fs/file/raw?path=%2Ftmp%2Fx.png') throw new Error('raw altered: ' + out[6]);

        const a = { id: 'i1', type: 'user', text: 'hi', images: [] };
        const b = { id: 'i1', type: 'user', text: 'hi', images: [{ url: '/uploads/1.png' }] };
        if (!snapItemChanged(a, b)) throw new Error('snapItemChanged missed images change');
        if (snapItemChanged(b, { ...b, images: [{ url: '/uploads/1.png' }] })) throw new Error('false positive on equal images');

        const sItems = [{ id: '1' }, { id: '2' }, { id: '3' }];
        const sMap = new Map(sItems.map((x) => [x.id, x]));
        if (!canMergeSnapshotTail(sItems, sMap, [{ id: '2' }, { id: '3' }, { id: '4' }])) throw new Error('tail append should merge');
        if (canMergeSnapshotTail(sItems, sMap, [{ id: '1' }, { id: '2' }, { id: 'mid' }, { id: '3' }])) throw new Error('mid backfill must force full render');
        print('JSC_OK');
        """
        proc = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, msg=f"jsc stderr: {proc.stderr}\nstdout: {proc.stdout}")
        self.assertIn("JSC_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
