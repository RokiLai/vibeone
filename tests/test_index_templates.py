"""Verify index.html template assembly and static JS asset registration."""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-secret-token")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibeone.routes.static_assets import _APP_SCRIPT_FILES, _STATIC_MEDIA_TYPES, render_index_html  # noqa: E402


class IndexTemplateAssemblyTest(unittest.TestCase):
    def test_render_index_includes_modals_and_valid_static_scripts(self):
        html = render_index_html()
        self.assertNotIn("<!-- INCLUDE:", html)
        self.assertNotIn("__APP_BUNDLE_V__", html)
        self.assertNotIn("__APP_CSS_V__", html)
        self.assertNotIn("__TAILWIND_CSS_V__", html)
        for marker in (
            'id="dir-modal"',
            'id="model-modal"',
            'id="diff-modal"',
            'id="file-preview-modal"',
            'id="settings-modal"',
            'id="image-modal"',
            'id="profile-login-modal"',
            'content="black"',
        ):
            self.assertIn(marker, html)

        self.assertRegex(html, r'<script\s+defer\s+src="/static/app\.bundle\.js\?v=[0-9a-f]{12}"')
        self.assertTrue((ROOT / "vendor" / "tailwind.min.css").is_file())
        for name in _APP_SCRIPT_FILES:
            self.assertIn(name, _STATIC_MEDIA_TYPES, f"Unregistered static script: {name}")
            self.assertTrue((ROOT / "static" / name).is_file(), f"Missing static script: {name}")

    def test_streaming_markdown_skips_highlight_until_flush(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        render_js = (ROOT / "static" / "app-chat-render.js").read_text(encoding="utf-8")
        harness = f"""
const renderCalls = [];
let highlightCalls = 0;
let scrollBottomCalls = 0;
let spacerUpdates = 0;
let btnSyncs = 0;
let rafQueue = [];
let timeouts = [];
const state = {{ itemsById: new Map(), renderTimers: new Map() }};
const els = {{ chatList: {{}}, emptyState: {{ classList: {{ add() {{}} }} }} }};
function requestAnimationFrame(fn) {{ rafQueue.push(fn); return rafQueue.length; }}
function cancelAnimationFrame() {{}}
function setTimeout(fn, ms) {{ timeouts.push({{ fn, ms }}); return timeouts.length; }}
function clearTimeout() {{}}
function scrollToBottom() {{ scrollBottomCalls += 1; }}
function updateTurnSpacer() {{ spacerUpdates += 1; }}
function syncScrollBottomBtn() {{ btnSyncs += 1; }}
function renderMarkdownInto(body, text, opts) {{ renderCalls.push({{ text, opts }}); }}
function highlightUnmarkedCodeIn() {{ highlightCalls += 1; }}
{render_js}
const body = {{ isConnected: true }};
const item = {{ id: 'a1', type: 'assistant', text: 'hello' }};
state.itemsById.set('a1', item);
scheduleStreamingMarkdownRender(item, body);
item.text = 'hello world streaming';
scheduleStreamingMarkdownRender(item, body);
// Single rAF should render the full latest text immediately without typewriter slicing
const rafCountBefore = rafQueue.length;
const fn = rafQueue.shift();
fn();
const callsDuringStream = renderCalls.slice();
const remainingRafAfterFirstFrame = rafQueue.length;
// Next delta before turn_end should be flushed immediately by finishStreamingMarkdownRenders
item.text = 'hello world streaming done';
scheduleStreamingMarkdownRender(item, body);
finishStreamingMarkdownRenders();
print(JSON.stringify({{
  rafCountBefore,
  remainingRafAfterFirstFrame,
  callsDuringStream,
  totalRenderCalls: renderCalls.length,
  lastRender: renderCalls[renderCalls.length - 1],
  highlightCalls,
  scrollBottomCalls,
  spacerUpdates,
  btnSyncs,
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["rafCountBefore"], 1)
        self.assertEqual(out["remainingRafAfterFirstFrame"], 0)
        self.assertEqual(len(out["callsDuringStream"]), 1)
        self.assertEqual(out["callsDuringStream"][0]["text"], "hello world streaming")
        self.assertTrue(out["callsDuringStream"][0]["opts"]["skipHighlight"])
        self.assertEqual(out["totalRenderCalls"], 2)
        self.assertEqual(out["lastRender"]["text"], "hello world streaming done")
        self.assertTrue(out["lastRender"]["opts"]["deferHighlight"])
        self.assertFalse(out["lastRender"]["opts"]["skipHighlight"])
        self.assertEqual(out["scrollBottomCalls"], 0)
        self.assertGreaterEqual(out["spacerUpdates"], 2)
        self.assertGreaterEqual(out["btnSyncs"], 2)

    def test_normal_flow_scroll_helpers_pin_user_and_preserve_prepend(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        md_js = (ROOT / "static" / "app-chat-markdown.js").read_text(encoding="utf-8")
        harness = f"""
const state = {{ lastScrollTop: 0, autoScroll: true, suppressAutoLoadUntil: 0, lastOlderLoadAt: 0, hasMoreItems: false, loadingOlderItems: false, items: [] }};
const chatScroll = {{ scrollTop: 1000, scrollHeight: 1700, clientHeight: 700, addEventListener() {{}} }};
const chatList = {{ style: {{ paddingBottom: '' }}, children: [] }};
const btnScrollBottom = {{ hidden: true, classList: {{ add() {{ btnScrollBottom.hidden = true; }}, toggle(c, v) {{ btnScrollBottom.hidden = Boolean(v); }} }}, addEventListener() {{}} }};
const els = {{ chatScroll, chatList, btnScrollBottom }};
{md_js}
const userNode = {{ isConnected: true, offsetTop: 1600, offsetHeight: 60, nextElementSibling: null }};
pinUserMessageToTop(userNode);
const pinnedTop = chatScroll.scrollTop;
const initialPadding = chatList.style.paddingBottom;
// Simulate assistant reply growing to 300px below userNode
const replyNode = {{ offsetTop: 1672, offsetHeight: 300, nextElementSibling: null }};
userNode.nextElementSibling = replyNode;
updateTurnSpacer();
const shrunkPadding = chatList.style.paddingBottom;
// Simulate prepending 500px of older messages at top
chatScroll.scrollTop = 200;
preserveScrollOnPrepend(() => {{ chatScroll.scrollHeight += 500; }});
const afterPrependTop = chatScroll.scrollTop;
print(JSON.stringify({{ pinnedTop, initialPadding, shrunkPadding, afterPrependTop, distBottom: getDistanceFromBottom(), distTop: getDistanceFromTop() }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["pinnedTop"], 1588)
        self.assertEqual(out["initialPadding"], "628px")
        self.assertEqual(out["shrunkPadding"], "316px")
        self.assertEqual(out["afterPrependTop"], 700)
        self.assertEqual(out["distTop"], 700)

    def test_session_open_pin_bottom_survives_programmatic_scroll_and_cancels_on_user_input(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        md_js = (ROOT / "static" / "app-chat-markdown.js").read_text(encoding="utf-8")
        harness = f"""
const listeners = {{}};
const rafQueue = [];
function requestAnimationFrame(fn) {{ rafQueue.push(fn); return rafQueue.length; }}
const state = {{ lastScrollTop: 0, autoScroll: false, suppressAutoLoadUntil: 0, lastOlderLoadAt: 0, hasMoreItems: false, loadingOlderItems: false, items: [] }};
const chatScroll = {{
  scrollTop: 0,
  scrollHeight: 2000,
  clientHeight: 700,
  addEventListener(ev, fn) {{ listeners[ev] = fn; }},
}};
const chatList = {{ style: {{ paddingBottom: '' }}, children: [], addEventListener() {{}} }};
const btnScrollBottom = {{ hidden: false, classList: {{ add() {{ btnScrollBottom.hidden = true; }}, toggle(c, v) {{ btnScrollBottom.hidden = Boolean(v); }} }}, addEventListener() {{}} }};
const els = {{ chatScroll, chatList, btnScrollBottom }};
{md_js}
armSessionOpenPinBottom(900);
const topAfterArm = chatScroll.scrollTop;
// Simulate late layout expansion + programmatic scroll event while pinned
chatScroll.scrollHeight = 2400;
listeners.scroll();
const activeAfterProgrammaticScroll = isSessionOpenPinBottomActive();
while (rafQueue.length) rafQueue.shift()();
const topAfterRaf = chatScroll.scrollTop;
// User wheel event cancels pin-bottom immediately
listeners.wheel({{ deltaY: -40 }});
const activeAfterWheel = isSessionOpenPinBottomActive();
print(JSON.stringify({{ topAfterArm, activeAfterProgrammaticScroll, topAfterRaf, activeAfterWheel }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["topAfterArm"], 1300)
        self.assertTrue(out["activeAfterProgrammaticScroll"])
        self.assertEqual(out["topAfterRaf"], 1700)
        self.assertFalse(out["activeAfterWheel"])

    def test_katex_math_extraction_and_rendering(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        katex_js = (ROOT / "vendor" / "katex.min.js").read_text(encoding="utf-8")
        math_js = (ROOT / "static" / "app-chat-math.js").read_text(encoding="utf-8")
        harness = f"""
const window = globalThis;
function escapeHtml(s) {{ return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }}
{katex_js}
{math_js}
const src = [
  'Inline $a_1 + b_2$ and \\\\(x^2\\\\).',
  'Code `$PATH` and:',
  '```bash',
  'echo $HOME + $USER',
  '```',
  'Price is $5 or \\\\$10.',
  '$$\\\\lim_{{x \\\\to a}} \\\\frac{{f(x)}}{{g(x)}} = L$$',
].join('\\n');
const extracted = extractMarkdownMath(src);
const rendered = restoreMarkdownMath(extracted.text, extracted.slots);
print(JSON.stringify({{
  slotCount: extracted.slots.length,
  hasKatexInline: rendered.includes('class="katex"'),
  hasKatexDisplay: rendered.includes('class="katex-display"'),
  keptInlineCode: rendered.includes('`$PATH`'),
  keptFenceCode: rendered.includes('echo $HOME + $USER'),
  keptPrice: rendered.includes('Price is $5'),
  noPlaceholdersLeft: !rendered.includes('@@VIBEMATH'),
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["slotCount"], 3)
        self.assertTrue(out["hasKatexInline"])
        self.assertTrue(out["hasKatexDisplay"])
        self.assertTrue(out["keptInlineCode"])
        self.assertTrue(out["keptFenceCode"])
        self.assertTrue(out["keptPrice"])
        self.assertTrue(out["noPlaceholdersLeft"])

    def test_progressive_chat_hydration_renders_tail_first_then_chunks(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        chat_js = (ROOT / "static" / "app-chat.js").read_text(encoding="utf-8")
        harness = f"""
const rafQueue = [];
const renderedBatches = [];
let currentBatch = [];
const state = {{
  items: [],
  itemsById: new Map(),
  hasMoreItems: false,
  isBusy: false,
  suppressAutoLoadUntil: 0,
  lastScrollTop: 0,
  autoScroll: true,
}};
const els = {{
  chatList: {{
    firstChild: null,
    querySelectorAll() {{ return []; }},
    appendChild() {{ renderedBatches.push(currentBatch.slice()); currentBatch = []; }},
    insertBefore() {{ renderedBatches.push(currentBatch.slice()); currentBatch = []; }},
  }},
  chatScroll: {{ scrollTop: 0 }},
  emptyState: {{ classList: {{ add() {{}}, remove() {{}} }} }},
  btnScrollBottom: {{ classList: {{ add() {{}}, toggle() {{}} }} }},
  btnQueueRun: {{ addEventListener() {{}} }},
  btnQueueClear: {{ addEventListener() {{}} }},
}};
const document = {{
  getElementById() {{ return null; }},
  createDocumentFragment() {{ return {{ querySelectorAll() {{ return []; }}, lastElementChild: null, appendChild() {{}} }}; }},
}};
function requestAnimationFrame(fn) {{ rafQueue.push(fn); return rafQueue.length; }}
function cancelAnimationFrame() {{}}
function createOrUpdateItemDom(it) {{ currentBatch.push(it.id); }}
function updateProcessGroupSummary() {{}}
{chat_js}
const items = Array.from({{ length: 40 }}, (_, i) => ({{ id: 'm_' + i, type: i % 2 === 0 ? 'user' : 'assistant', text: 'x' }}));
renderAllItems(items);
const initialCount = renderedBatches[0].length;
while (rafQueue.length) {{
  const fn = rafQueue.shift();
  fn();
}}
print(JSON.stringify({{ initialCount, totalBatches: renderedBatches.length, totalRendered: renderedBatches.reduce((a, b) => a + b.length, 0), itemsByIdSize: state.itemsById.size }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["initialCount"], 20)
        self.assertGreaterEqual(out["totalBatches"], 2)
        self.assertEqual(out["totalRendered"], 40)
        self.assertEqual(out["itemsByIdSize"], 40)

    def test_user_message_renders_markdown_and_keeps_quote_split(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.exists(jsc):
            self.skipTest("JavaScriptCore jsc not available")
        render_js = (ROOT / "static" / "app-chat-render.js").read_text(encoding="utf-8")
        app_css = (ROOT / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".md-body-user", app_css)

        harness = f"""
const mdCalls = [];
const state = {{ items: [], itemsById: new Map(), isBusy: false }};
const els = {{
  chatList: {{ appendChild() {{}} }},
  emptyState: {{ classList: {{ add() {{}} }} }},
}};
const CSS = {{ escape(s) {{ return String(s); }} }};
function escapeHtml(s) {{ return String(s); }}
function formatClockTime() {{ return '04:00'; }}
const MSG_ACTION_BTN_CLS = 'btn';
function parseUserMessageQuote(text) {{
  if (text.startsWith('> ')) {{
    const idx = text.indexOf('\\n\\n');
    if (idx >= 0) return {{ quote: text.slice(2, idx), body: text.slice(idx + 2) }};
  }}
  return {{ quote: '', body: text }};
}}
function stripMarkdownForQuote(s) {{ return s; }}
function renderMarkdownInto(el, text, opts) {{
  mdCalls.push({{ targetClass: el.className, text, deferHighlight: Boolean(opts && opts.deferHighlight) }});
}}
const document = {{
  querySelector() {{ return null; }},
  createElement() {{
    const node = {{
      dataset: {{}},
      className: '',
      _html: '',
      set innerHTML(v) {{ this._html = v; }},
      get innerHTML() {{ return this._html; }},
      querySelector(sel) {{
        if (sel === '.md-body-user' && this._html.indexOf('md-body-user') >= 0) {{
          return {{ className: 'md-body md-body-user' }};
        }}
        return null;
      }},
    }};
    return node;
  }},
}};
{render_js}
createOrUpdateItemDom({{ id: 'u1', type: 'user', text: '## 标题\\n\\n**加粗** `code`' }}, {{ bulk: true, fresh: true }});
createOrUpdateItemDom({{ id: 'u2', type: 'user', text: '> 引用的内容\\n\\n- 条目一\\n- 条目二' }}, {{ bulk: true, fresh: true }});
createOrUpdateItemDom({{ id: 'u3', type: 'user', text: '', images: [{{ url: '/uploads/a.png' }}] }}, {{ bulk: true, fresh: true }});
print(JSON.stringify(mdCalls));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        calls = json.loads(res.stdout.strip())
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["targetClass"], "md-body md-body-user")
        self.assertEqual(calls[0]["text"], "## 标题\n\n**加粗** `code`")
        self.assertTrue(calls[0]["deferHighlight"])
        self.assertEqual(calls[1]["text"], "- 条目一\n- 条目二")
        self.assertTrue(calls[1]["deferHighlight"])


if __name__ == "__main__":
    unittest.main()
