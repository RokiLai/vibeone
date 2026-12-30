import asyncio
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from vibeone.engines.acp import AgyACPManager
from vibeone.engines.muse import MuseEngineManager
from vibeone.engines.state_helpers import normalize_quote_meta
from vibeone.muse_store import MuseStore
from vibeone.store import SessionStore

REPO_ROOT = Path(__file__).resolve().parent.parent
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")


class QuoteMetadataTests(unittest.TestCase):
    def test_normalize_quote_meta(self):
        self.assertIsNone(normalize_quote_meta(None))
        self.assertIsNone(normalize_quote_meta({}))
        self.assertIsNone(normalize_quote_meta({"text": "   "}))

        q = normalize_quote_meta(
            {"text": "line1\r\n  line2", "item_id": "asst_123", "is_selection": True}
        )
        self.assertEqual(
            q,
            {"text": "line1\n  line2", "item_id": "asst_123", "is_selection": True},
        )

        q_plain = normalize_quote_meta({"excerpt": "hello", "is_selection": False})
        self.assertEqual(q_plain, {"text": "hello"})

        q_long = normalize_quote_meta({"text": "a" * 2500})
        self.assertEqual(len(q_long["text"]), 2001)
        self.assertTrue(q_long["text"].endswith("…"))

    def test_acp_prompt_and_queue_preserve_quote(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                store = SessionStore(Path(tmp) / "vibeone.db")
                mgr = AgyACPManager(workdir=tmp, store=store, profile="acp")
                sid = "sid_quote_test"
                mgr.session_id = sid
                mgr._get_or_create_runtime(sid, workdir=tmp, title="Quote Test")

                async def _noop_start():
                    return None

                captured = []

                async def _fake_run_turn(turn_sid, prompt_text, images=None):
                    captured.append((turn_sid, prompt_text))

                mgr.start = _noop_start
                mgr._run_prompt_turn = _fake_run_turn

                quote_payload = {
                    "item_id": "asst_abc",
                    "text": "def foo():\n    return 42",
                    "is_selection": True,
                }
                res = await mgr.send_prompt(
                    text="<quoted_selection>\ndef foo():\n    return 42\n</quoted_selection>\n\n帮我重构",
                    display_text="帮我重构",
                    quote=quote_payload,
                    sid=sid,
                )
                self.assertFalse(res.get("queued"))
                rt = mgr._runtimes[sid]
                if rt.prompt_task:
                    await rt.prompt_task

                self.assertEqual(len(captured), 1)
                self.assertIn("<quoted_selection>", captured[0][1])
                self.assertEqual(rt.items[-1]["text"], "帮我重构")
                self.assertEqual(rt.items[-1]["quote"], quote_payload)

                # Persisted in SQLite
                loaded = store.load_items(sid)
                self.assertEqual(loaded[-1]["quote"], quote_payload)
                self.assertEqual(loaded[-1]["text"], "帮我重构")

                # When busy, queued prompt preserves quote metadata
                rt.is_busy = True
                q_res = await mgr.send_prompt(
                    text="<quoted_reply>\n摘要\n</quoted_reply>\n\n继续",
                    display_text="继续",
                    quote={"item_id": "asst_xyz", "text": "摘要"},
                    sid=sid,
                )
                self.assertTrue(q_res.get("queued"))
                self.assertEqual(rt.queued_prompts[0]["quote"], {"item_id": "asst_xyz", "text": "摘要"})

        asyncio.run(_run())

    def test_muse_prompt_preserves_quote_and_title_fallback(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                store = SessionStore(Path(tmp) / "vibeone.db")
                muse_store = MuseStore(Path(tmp) / "muse.db")
                mgr = MuseEngineManager(workdir=tmp, store=store, profile="muse", muse_store=muse_store)
                sid = "muse_quote_sid"
                mgr.session_id = sid
                mgr._get_or_create_runtime(sid, workdir=tmp, title="新会话")

                quote_payload = {"item_id": "muse_1", "text": "这是一段被引用的内容"}
                await mgr.send_prompt(
                    text="<quoted_reply>\n这是一段被引用的内容\n</quoted_reply>",
                    display_text="",
                    quote=quote_payload,
                    sid=sid,
                )
                loaded = store.load_items(sid)
                self.assertEqual(loaded[0]["text"], "")
                self.assertEqual(loaded[0]["quote"], quote_payload)
                self.assertEqual(mgr._runtimes[sid].title, "这是一段被引用的内容")

        asyncio.run(_run())

    def test_frontend_quote_helpers_in_jsc(self):
        if not JSC_BIN.exists():
            self.skipTest("jsc not available")
        quote_js = (REPO_ROOT / "static" / "app-chat-quote.js").read_text(encoding="utf-8")
        driver = """
        const escapeHtml = (s) => String(s || '');
        const state = { quotedReply: null, isBusy: false };
        const els = {};
        """ + quote_js + """
        const sel = normalizeSelectionForQuote("  const a = 1;\\n  const b = 2;\\n");
        const payload = buildQuotedPromptPayload("解释一下", {
          text: sel,
          excerpt: makeQuotePreviewText(sel),
          itemId: "asst_42",
          isSelection: true,
        });
        const extractedNew = extractUserItemQuote({
          text: "> 用户自己写的引用",
          quote: { item_id: "asst_42", text: sel, is_selection: true },
        });
        const extractedLegacy = extractUserItemQuote({
          text: "> 旧格式摘要\\n\\n我的问题",
        });
        print(JSON.stringify({ sel, payload, extractedNew, extractedLegacy }));
        """
        proc = subprocess.run([str(JSC_BIN), "-e", driver], capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout.strip())
        self.assertEqual(out["sel"], "  const a = 1;\n  const b = 2;")
        self.assertIn("<quoted_selection>\n  const a = 1;\n  const b = 2;\n</quoted_selection>\n\n解释一下", out["payload"]["text"])
        self.assertEqual(out["payload"]["display_text"], "解释一下")
        self.assertEqual(out["payload"]["quote"], {"text": "  const a = 1;\n  const b = 2;", "item_id": "asst_42", "is_selection": True})
        # User's own markdown blockquote in body must NOT be misparsed when structured quote exists
        self.assertEqual(out["extractedNew"]["body"], "> 用户自己写的引用")
        self.assertEqual(out["extractedNew"]["itemId"], "asst_42")
        self.assertTrue(out["extractedNew"]["isSelection"])
        # Legacy quote still parsed cleanly
        self.assertEqual(out["extractedLegacy"]["text"], "旧格式摘要")
        self.assertEqual(out["extractedLegacy"]["body"], "我的问题")


if __name__ == "__main__":
    unittest.main()
