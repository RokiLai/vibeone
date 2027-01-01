"""Regression tests for per-session card isolation and WS switch barriers."""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

from starlette.websockets import WebSocketState

from vibeone.engines.acp import AgyACPManager, SessionRuntime
from vibeone.routes.ws import build_ws_router
from vibeone.store import SessionStore

ROOT = Path(__file__).resolve().parent.parent


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    return jsc if os.path.isfile(jsc) else (shutil.which("jsc") or "")


class _FakeBroadcastWS:
    def __init__(self) -> None:
        self.messages = []

    async def send_text(self, payload: str) -> None:
        self.messages.append(json.loads(payload))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        pass


class _FakeEndpointWS:
    def __init__(self, query_params=None) -> None:
        self.query_params = query_params or {}
        self.client_state = WebSocketState.CONNECTED
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.sent = []

    async def accept(self) -> None:
        pass

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.client_state = WebSocketState.DISCONNECTED

    async def receive_text(self) -> str:
        item = await self.incoming.get()
        if isinstance(item, BaseException):
            raise item
        return item


class _FakePoolForSwitch:
    def __init__(self, managers, active_profile: str) -> None:
        self._managers = dict(managers)
        self.active = self._managers[active_profile]
        self.current_profile = active_profile
        self.clients = set()
        self._client_visible = {}
        self._client_views = {}
        self.switch_gate = None
        self.switch_started = asyncio.Event()
        self.error_sent = asyncio.Event()
        self.fail_profiles = set()

    def get_manager(self, profile: str):
        return self._managers[profile]

    async def ensure_profile_ready(self, profile: str):
        if profile in self.fail_profiles:
            raise RuntimeError(f"profile {profile} unavailable")
        if self.switch_gate is not None and profile != self.active.current_profile:
            self.switch_started.set()
            await self.switch_gate.wait()
        return self._managers[profile], True

    def get_client_view(self, ws):
        view = self._client_views.get(ws)
        if not view:
            return self.active.current_profile, self.active.session_id
        return view["profile"], view["session_id"]

    def set_client_view(self, ws, profile: str, session_id):
        self._client_views[ws] = {"profile": profile, "session_id": session_id}

    async def send_ws_text(self, ws, payload: str) -> bool:
        if ws.client_state != WebSocketState.CONNECTED:
            return False
        ws.sent.append(json.loads(payload))
        if ws.sent[-1].get("type") == "toast":
            self.error_sent.set()
        return True

    def remove_client(self, ws) -> None:
        self.clients.discard(ws)
        self._client_visible.pop(ws, None)
        self._client_views.pop(ws, None)


class CardSessionIsolationBackendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = self._tmp.name
        self.store = SessionStore(Path(self.workdir) / "test.db")
        self.clients, self.client_visible, self.client_views = set(), {}, {}

    async def asyncTearDown(self) -> None:
        self.store._conn.close()
        self._tmp.cleanup()

    def _make_mgr(self, profile: str, sid: str) -> AgyACPManager:
        mgr = AgyACPManager(
            self.workdir, self.store, profile=profile,
            clients=self.clients, client_visible=self.client_visible, client_views=self.client_views,
        )
        mgr.connected = True
        mgr.session_id = sid
        mgr._runtimes[sid] = SessionRuntime(sid, self.workdir, f"{profile} {sid}")
        return mgr

    async def test_broadcast_injects_profile_and_session_id_without_mutating_event(self):
        mgr = self._make_mgr("agy2", "s1")
        ws = _FakeBroadcastWS()
        self.clients.add(ws)
        self.client_views[ws] = {"profile": "agy2", "session_id": "s1"}

        orig = {"type": "item_upsert", "data": {"id": "m1", "type": "assistant", "text": "hi"}}
        await mgr.broadcast(orig, sid="s1")
        self.assertNotIn("profile", orig)
        self.assertNotIn("session_id", orig)
        self.assertEqual(ws.messages[0]["profile"], "agy2")
        self.assertEqual(ws.messages[0]["session_id"], "s1")

        await mgr.broadcast({"type": "sessions_changed"})
        self.assertEqual(ws.messages[1]["profile"], "agy2")
        self.assertNotIn("session_id", ws.messages[1])

    async def test_ws_switch_profile_detaches_before_await_and_restores_on_error(self):
        agy_mgr = self._make_mgr("agy", "s1")
        codex_mgr = self._make_mgr("codex", "c1")
        pool = _FakePoolForSwitch({"agy": agy_mgr, "codex": codex_mgr}, active_profile="agy")
        pool.clients, pool._client_visible, pool._client_views = self.clients, self.client_visible, self.client_views
        pool.switch_gate = asyncio.Event()
        pool.fail_profiles.add("broken")

        async def _send_ws(ws_obj, payload: str) -> bool:
            return await pool.send_ws_text(ws_obj, payload)

        agy_mgr.send_ws_text = _send_ws
        codex_mgr.send_ws_text = _send_ws

        _, handlers = build_ws_router(lambda: pool, lambda _w: True, lambda _w: True)
        ws = _FakeEndpointWS({"profile": "agy", "session": "s1"})
        task = asyncio.create_task(handlers["websocket_endpoint"](ws))

        try:
            await asyncio.sleep(0.02)
            self.assertEqual(ws.sent[0]["type"], "snapshot")
            self.assertEqual(ws.sent[0]["data"]["current_profile"], "agy")

            await ws.incoming.put(json.dumps({"type": "switch_profile", "profile": "codex"}))
            await asyncio.wait_for(pool.switch_started.wait(), timeout=1.0)
            self.assertEqual(pool.get_client_view(ws), ("codex", None))

            before_count = len(ws.sent)
            await agy_mgr.broadcast({"type": "item_upsert", "data": {"id": "stale_1"}}, sid="s1")
            self.assertEqual(len(ws.sent), before_count)

            pool.switch_gate.set()
            await asyncio.sleep(0.03)
            self.assertEqual(pool.get_client_view(ws), ("codex", "c1"))
            self.assertEqual(ws.sent[-1]["type"], "snapshot")
            self.assertEqual(ws.sent[-1]["data"]["current_profile"], "codex")

            await ws.incoming.put(json.dumps({"type": "switch_profile", "profile": "broken"}))
            await asyncio.sleep(0.03)
            self.assertEqual(pool.get_client_view(ws), ("codex", "c1"))
            self.assertEqual(ws.sent[-1]["type"], "toast")
            self.assertEqual(ws.sent[-1]["data"]["level"], "error")
        finally:
            await ws.incoming.put(RuntimeError('Cannot call "receive" once a disconnect message has been received.'))
            await asyncio.wait_for(task, timeout=1.0)

    async def test_overlapping_profile_failure_restores_last_ready_view(self):
        for during_read in (False, True):
            managers = {p: self._make_mgr(p, sid) for p, sid in (("agy", "s1"), ("codex", "c1"))}
            pool = _FakePoolForSwitch(managers, "agy")
            gate = asyncio.Event()
            if during_read:
                managers["codex"].mark_session_read = lambda sid: pool.switch_started.set() or True
                managers["codex"].broadcast_unread_update = gate.wait
            else:
                pool.switch_gate = gate
            pool.fail_profiles.add("broken")
            _, handlers = build_ws_router(lambda: pool, lambda _w: True, lambda _w: True)
            ws = _FakeEndpointWS()
            task = asyncio.create_task(handlers["websocket_endpoint"](ws))
            try:
                await ws.incoming.put(json.dumps({"type": "switch_profile", "profile": "codex"}))
                await asyncio.wait_for(pool.switch_started.wait(), 1)
                self.assertEqual(pool.get_client_view(ws), ("codex", "c1" if during_read else None))
                await ws.incoming.put(json.dumps({"type": "switch_profile", "profile": "broken"}))
                await asyncio.wait_for(pool.error_sent.wait(), 1)
                self.assertEqual(pool.get_client_view(ws), ("agy", "s1"))
                gate.set()
                await asyncio.sleep(0)
                self.assertEqual(pool.get_client_view(ws), ("agy", "s1"))
                self.assertEqual([m["type"] for m in ws.sent], ["snapshot", "toast"])
            finally:
                await ws.incoming.put(RuntimeError("WebSocket is not connected"))
                await asyncio.wait_for(task, 1)


class CardSessionIsolationFrontendTests(unittest.TestCase):
    def _run_jsc(self, script: str) -> dict:
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        res = subprocess.run([jsc, "-e", script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"jsc failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return json.loads(res.stdout.strip())

    def _dom_preamble(self) -> str:
        return """
class ClassList {
  constructor(el) { this.el = el; this._set = new Set(); }
  _sync() { this.el._className = Array.from(this._set).join(' '); }
  add(...cs) { cs.forEach((c) => c && this._set.add(c)); this._sync(); }
  remove(...cs) { cs.forEach((c) => this._set.delete(c)); this._sync(); }
  toggle(c, f) { if (f === undefined) { if (this._set.has(c)) this._set.delete(c); else this._set.add(c); } else if (f) this._set.add(c); else this._set.delete(c); this._sync(); }
  contains(c) { return this._set.has(c); }
}
class MockNode {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase(); this.id = ''; this.dataset = {}; this.children = [];
    this.parentNode = null; this.style = {}; this._className = ''; this.classList = new ClassList(this);
    this.listeners = {}; this.textContent = ''; this._innerHTML = ''; this._subMap = {};
  }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ''); this.classList._set = new Set(this._className.split(/\\s+/).filter(Boolean)); }
  get isConnected() { let c = this; while (c) { if (c === docRoot) return true; c = c.parentNode; } return false; }
  get firstChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  get nextSibling() { if (!this.parentNode) return null; const i = this.parentNode.children.indexOf(this); return i >= 0 ? (this.parentNode.children[i + 1] || null) : null; }
  remove() { if (!this.parentNode) return; const i = this.parentNode.children.indexOf(this); if (i >= 0) this.parentNode.children.splice(i, 1); this.parentNode = null; }
  appendChild(ch) {
    if (!ch) return ch;
    if (ch.isFragment) { ch.children.slice().forEach((c) => this.appendChild(c)); return ch; }
    ch.remove(); ch.parentNode = this; this.children.push(ch); return ch;
  }
  insertBefore(ch, ref) {
    if (!ref) return this.appendChild(ch);
    if (ch.isFragment) { ch.children.slice().forEach((c) => this.insertBefore(c, ref)); return ch; }
    ch.remove(); ch.parentNode = this;
    const i = this.children.indexOf(ref);
    if (i < 0) this.children.push(ch); else this.children.splice(i, 0, ch);
    return ch;
  }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  click() { (this.listeners.click || []).forEach((fn) => fn({ target: this, preventDefault() {}, stopPropagation() {} })); }
  set innerHTML(v) {
    this._innerHTML = String(v || '');
    if (this._innerHTML.includes('local-card-body')) {
      this._subMap = { '.local-card-dot': new MockNode('span'), '.local-card-status': new MockNode('span'), '.local-card-body': new MockNode('div'), '.local-card-close': new MockNode('button') };
    } else if (this._innerHTML.includes('btw-body')) {
      this._subMap = { '.btw-dot': new MockNode('span'), '.btw-status': new MockNode('span'), '.btw-body': new MockNode('div'), '.btw-close': new MockNode('button') };
    }
  }
  get innerHTML() { return this._innerHTML; }
  _matches(sel) {
    if (sel.startsWith(':scope > ')) sel = sel.slice(9);
    if (sel === '[data-item-id]') return this.dataset.itemId !== undefined;
    if (sel === '[data-ephemeral-card]') return this.dataset.ephemeralCard !== undefined;
    if (sel === '[data-btw-id]') return this.dataset.btwId !== undefined;
    if (sel === '[data-local-card-id]') return this.dataset.localCardId !== undefined;
    if (sel === 'details.process-group') return this.tagName === 'DETAILS' && this.classList.contains('process-group');
    if (sel === '#load-older-bar') return this.id === 'load-older-bar';
    if (sel === '#session-switch-placeholder') return this.id === 'session-switch-placeholder';
    return false;
  }
  querySelectorAll(selStr) {
    const parts = selStr.split(',').map((s) => s.trim()).filter(Boolean), out = [], directOnly = parts.every((p) => p.startsWith(':scope > '));
    const walk = (n) => { for (const ch of n.children) { if (parts.some((p) => ch._matches(p))) out.push(ch); if (!directOnly) walk(ch); } };
    walk(this); return out;
  }
  querySelector(sel) { return this._subMap[sel] || this.querySelectorAll(sel)[0] || null; }
}
const docRoot = new MockNode('html'), byId = new Map();
function makeEl(id, tag = 'div') { const el = new MockNode(tag); el.id = id; byId.set(id, el); return el; }
const chatScroll = makeEl('chat-scroll', 'main'), chatList = makeEl('chat-list', 'div');
chatList.appendChild(makeEl('empty-state', 'div')); chatScroll.appendChild(chatList); docRoot.appendChild(chatScroll);
['auth-overlay', 'offline-overlay'].forEach((id) => { const e = makeEl(id); e.classList.add('hidden'); docRoot.appendChild(e); });
const dynamicIds = new Set(['session-switch-placeholder', 'load-older-bar']);
const document = {
  visibilityState: 'visible',
  getElementById(id) {
    const walk = (n) => { if (n.id === id) return n; for (const ch of n.children) { const r = walk(ch); if (r) return r; } return null; };
    const found = walk(docRoot);
    if (found || dynamicIds.has(id)) return found;
    if (!byId.has(id)) { const el = makeEl(id); docRoot.appendChild(el); }
    return byId.get(id);
  },
  createElement(tag) { return new MockNode(tag); },
  createDocumentFragment() { return { isFragment: true, children: [], appendChild(c) { c.remove(); this.children.push(c); }, querySelectorAll() { return []; }, get lastElementChild() { return this.children[this.children.length - 1] || null; } }; },
  addEventListener() {},
};
const window = { addEventListener() {}, sessionStorage: { getItem() { return null; }, setItem() {} }, localStorage: { getItem() { return null; }, setItem() {} } };
const marked = { setOptions() {} }; const CSS = { escape: (x) => String(x) };
function setTimeout() { return 1; } function clearTimeout() {} function setInterval() { return 2; } function clearInterval() {}
function requestAnimationFrame(fn) { return setTimeout(fn, 0); } function cancelAnimationFrame() {}
"""

    def test_ephemeral_btw_and_local_cards_isolated_across_sessions(self):
        boot_js = (ROOT / "static" / "app-bootstrap.js").read_text(encoding="utf-8")
        helpers_js = (ROOT / "static" / "app-chat-helpers.js").read_text(encoding="utf-8")
        cards_js = (ROOT / "static" / "app-composer-cards.js").read_text(encoding="utf-8")
        chat_js = (ROOT / "static" / "app-chat.js").read_text(encoding="utf-8")
        harness = f"""
{self._dom_preamble()}
let syncScrollBtnCalls = 0;
function scrollToBottom() {{}} function syncScrollBottomBtn() {{ syncScrollBtnCalls += 1; }}
function renderMarkdownInto(el, md) {{ el.innerHTML = '<md>' + md + '</md>'; }}
function createOrUpdateItemDom(item, opts) {{
  const c = (opts && opts.container) || els.chatList, n = document.createElement('div');
  n.dataset.itemId = item.id; n.dataset.itemType = item.type || 'assistant'; c.appendChild(n); return n;
}}
function sendWs() {{ return true; }}
{boot_js}
{helpers_js}
{cards_js}
{chat_js}

state.currentProfile = 'codex'; state.currentSessionId = 's1';
renderAllItems([{{ id: 'm1', type: 'assistant', text: 'hello' }}]);
createBtwCard('btw_1', 'why?');
const oldLocalCtrl = appendLocalInfoCard('/quota', '<p>stale</p>', {{ loading: true }});
const localCtrl = appendLocalInfoCard('/quota', '<p>loading</p>', {{ loading: true }});
const usageCtrl = appendLocalInfoCard('/usage · 会话用量与状态', '<p>usage</p>', {{ cardKey: 'usage' }});
const syncBeforeStale = syncScrollBtnCalls;
oldLocalCtrl.setContent('<div>stale replaced</div>', {{ loading: false }});
const replacedCardNoop = oldLocalCtrl.bodyEl.innerHTML === '<p>stale</p>' && !oldLocalCtrl.card.isConnected && !ephemeralCards.has(oldLocalCtrl.card.dataset.localCardId) && syncScrollBtnCalls === syncBeforeStale;
const s1QuotaCount = els.chatList.querySelectorAll('[data-local-card-id]').filter((n) => n.dataset.localCardKey === 'quota').length;
const localHasItemId = localCtrl.card.dataset.itemId !== undefined;
const mountedInS1 = els.chatList.querySelectorAll('[data-ephemeral-card]').length;

cacheCurrentSessionView();
const s1CacheEntry = _sessionViewCache.get(_sessionCacheKey('codex', 's1'));
const cachedFragmentHasEphemeral = s1CacheEntry.fragment.children.some((c) => c.dataset && c.dataset.ephemeralCard);

state.currentSessionId = 's2'; renderAllItems([]);
const mountedInS2 = els.chatList.querySelectorAll('[data-ephemeral-card]').length;
const s2EmptyVisible = !els.emptyState.classList.contains('hidden');

const syncBeforeBg = syncScrollBtnCalls;
updateBtwCardDelta('btw_1', 'answer ');
finishBtwCard('btw_1', 'answer done', '');
localCtrl.setContent('<div>quota ok</div>', {{ loading: false }});
const syncCallsDelta = syncScrollBtnCalls - syncBeforeBg;
const mountedInS2AfterBg = els.chatList.querySelectorAll('[data-ephemeral-card]').length;

const s2QuotaCtrl = appendLocalInfoCard('/quota', '<p>s2 quota</p>', {{ cardKey: 'quota' }});
const s1QuotaKeptAcrossSessions = ephemeralCards.has(localCtrl.card.dataset.localCardId);
s2QuotaCtrl.card.querySelector('.local-card-close').click();
const s2EmptyAfterClose = !els.emptyState.classList.contains('hidden') && !ephemeralCards.has(s2QuotaCtrl.card.dataset.localCardId);

state.currentProfile = 'agy'; state.currentSessionId = 'a1';
renderAllItems([{{ id: 'a_m1', type: 'assistant', text: 'agy' }}]);
const mountedInAgy = els.chatList.querySelectorAll('[data-ephemeral-card]').length;

state.currentProfile = 'codex'; restoreCachedSessionView('codex', 's1');
const mountedBackInS1 = els.chatList.querySelectorAll('[data-ephemeral-card]').length;
const btwHtmlAfterReturn = btwCards.get('btw_1').bodyEl.innerHTML;
const localHtmlAfterReturn = localCtrl.bodyEl.innerHTML;

state.items = [];
els.chatList.querySelectorAll('[data-item-id]').forEach((n) => n.remove());
localCtrl.card.querySelector('.local-card-close').click();
localCtrl.setContent('<div>after close</div>', {{ loading: false }});
const closedLocalNoop = localCtrl.bodyEl.innerHTML === '<div>quota ok</div>' && !ephemeralCards.has(localCtrl.card.dataset.localCardId);
usageCtrl.card.querySelector('.local-card-close').click();
btwCards.get('btw_1').card.querySelector('.btw-close').click();
const emptyRestoredAfterClose = !els.emptyState.classList.contains('hidden');

print(JSON.stringify({{
  localHasItemId, replacedCardNoop, s1QuotaCount, mountedInS1, cachedFragmentHasEphemeral,
  mountedInS2, s2EmptyVisible, syncCallsDelta, mountedInS2AfterBg, s1QuotaKeptAcrossSessions,
  s2EmptyAfterClose, mountedInAgy, mountedBackInS1, btwHtmlAfterReturn, localHtmlAfterReturn,
  closedLocalNoop, emptyRestoredAfterClose,
}}));
"""
        out = self._run_jsc(harness)
        self.assertFalse(out["localHasItemId"])
        self.assertTrue(out["replacedCardNoop"])
        self.assertEqual(out["s1QuotaCount"], 1)
        self.assertEqual(out["mountedInS1"], 3)
        self.assertFalse(out["cachedFragmentHasEphemeral"])
        self.assertEqual(out["mountedInS2"], 0)
        self.assertTrue(out["s2EmptyVisible"])
        self.assertEqual(out["syncCallsDelta"], 0)
        self.assertEqual(out["mountedInS2AfterBg"], 0)
        self.assertTrue(out["s1QuotaKeptAcrossSessions"])
        self.assertTrue(out["s2EmptyAfterClose"])
        self.assertEqual(out["mountedInAgy"], 0)
        self.assertEqual(out["mountedBackInS1"], 3)
        self.assertEqual(out["btwHtmlAfterReturn"], "<md>answer done</md>")
        self.assertEqual(out["localHtmlAfterReturn"], "<div>quota ok</div>")
        self.assertTrue(out["closedLocalNoop"])
        self.assertTrue(out["emptyRestoredAfterClose"])

    def test_ws_switch_barriers_and_tail_merge_guards(self):
        boot_js = (ROOT / "static" / "app-bootstrap.js").read_text(encoding="utf-8")
        helpers_js = (ROOT / "static" / "app-chat-helpers.js").read_text(encoding="utf-8")
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        display_js = (ROOT / "static" / "app-profile-display.js").read_text(encoding="utf-8")
        profiles_js = (ROOT / "static" / "app-profiles.js").read_text(encoding="utf-8")
        harness = f"""
{self._dom_preamble()}
const WebSocket = {{ CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 }};
class URLSearchParams {{ constructor() {{ this.p = []; }} set(k, v) {{ this.p.push(k + '=' + v); }} toString() {{ return this.p.join('&'); }} }}
let createdWs = null;
function openVibeSocket() {{ createdWs = {{ readyState: 1, send() {{}}, close() {{ this.readyState = 3; }} }}; return createdWs; }}
let domCreates = [], applyStatusCalls = 0;
const pushState = {{}};
function showToast() {{}} function showAuthOverlay() {{}} function loadSidebarSessions() {{}}
function isSidebarSessionsVisible() {{ return false; }} function renderSidebarSessions() {{}}
function loadProfiles() {{}} function renderProfileHeader() {{}} function renderProfileList() {{}} function persistCurrentView() {{}}
function applyStatus(s) {{ applyStatusCalls += 1; if (s && s.current_profile) state.currentProfile = s.current_profile; if (s && s.session_id) state.currentSessionId = s.session_id; }}
function applyUsage() {{}} function renderPermissions() {{}} function renderQueueBar() {{}}
function scrollToBottom() {{}} function collapseCompletedProcessGroups() {{}} function resetFullTextSearchState() {{}}
function updateComposerActionButton() {{}} function showSessionSwitchPlaceholder() {{}}
function cacheCurrentSessionView() {{}} function restoreCachedSessionView() {{ return false; }}
function createOrUpdateItemDom(it) {{ domCreates.push(it.id); }}
function renderAllItems(items) {{ state.items = items.slice(); state.itemsById = new Map(items.map((x) => [x.id, x])); }}
{boot_js}
{helpers_js}
{ws_js}
{display_js}
{profiles_js}

state.booted = true; state.currentProfile = 'codex'; state.currentSessionId = 'c1';
state.profiles = [
  {{ name: 'codex', backend: 'codex', warm: true, email: 'c@test' }},
  {{ name: 'agy', backend: 'agy', warm: true, email: 'a@test' }},
];
renderAllItems([{{ id: 'c_1', type: 'assistant', text: 'codex' }}]);
state.totalItems = 1; connectWs();

switchProfile('agy');
const barrierProfile = state.switchingToProfile;

createdWs.onmessage({{ data: JSON.stringify({{ type: 'item_upsert', profile: 'codex', session_id: 'c1', data: {{ id: 'leak_item', type: 'assistant', text: 'leak' }} }}) }});
createdWs.onmessage({{ data: JSON.stringify({{ type: 'text_delta', profile: 'codex', session_id: 'c1', data: {{ item_id: 'leak_delta', delta: 'x' }} }}) }});
createdWs.onmessage({{ data: JSON.stringify({{ type: 'permission_request', profile: 'codex', session_id: 'c1', data: {{ key: 'p1', tool_call: {{ name: 'bash' }} }} }}) }});
createdWs.onmessage({{ data: JSON.stringify({{ type: 'status', profile: 'codex', session_id: 'c1', data: {{ current_profile: 'codex', session_id: 'c1' }} }}) }});
createdWs.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'codex', session_id: 'c1', items: [{{ id: 'c_1' }}], total_items: 1 }} }}) }});
const leaksDuringSwitch = {{ domCount: domCreates.length, permSize: state.pendingPermissions.size, applyStatusCalls, stillSwitchingTo: state.switchingToProfile }};

createdWs.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'agy', session_id: 'a1', items: [{{ id: 'a_1', type: 'assistant', text: 'agy' }}], total_items: 1 }} }}) }});
const afterTargetSnap = {{ switchingToProfile: state.switchingToProfile, currentProfile: state.currentProfile, currentSessionId: state.currentSessionId, itemIds: state.items.map((x) => x.id) }};

createdWs.onmessage({{ data: JSON.stringify({{ type: 'item_upsert', profile: 'agy', session_id: 'a_other', data: {{ id: 'leak_other_sid', type: 'assistant', text: 'bad' }} }}) }});
createdWs.onmessage({{ data: JSON.stringify({{ type: 'permission_request', profile: 'agy', session_id: 'a_other', data: {{ key: 'p_other', tool_call: {{ name: 'bash' }} }} }}) }});

const tailBase = [{{ id: '1' }}, {{ id: '2' }}, {{ id: '3' }}];
const tailForeign = [{{ id: '1' }}, {{ id: '2' }}, {{ id: 'FOREIGN' }}];
const midForeign = [{{ id: '1' }}, {{ id: 'FOREIGN' }}, {{ id: '2' }}];
const tailMergeContiguous = canMergeSnapshotTail(tailBase, new Map(tailBase.map((x) => [x.id, x])), [{{ id: '2' }}, {{ id: '3' }}, {{ id: '4' }}]);
const tailMergeRejectsForeignTail = canMergeSnapshotTail(tailForeign, new Map(tailForeign.map((x) => [x.id, x])), [{{ id: '1' }}, {{ id: '2' }}, {{ id: '3' }}]);
const tailMergeRejectsForeignMid = canMergeSnapshotTail(midForeign, new Map(midForeign.map((x) => [x.id, x])), [{{ id: '1' }}, {{ id: '2' }}]);

print(JSON.stringify({{
  barrierProfile, leaksDuringSwitch, afterTargetSnap,
  itemsAfterOtherSidEvent: state.items.map((x) => x.id),
  permsAfterOtherSidEvent: state.pendingPermissions.size,
  tailMergeContiguous, tailMergeRejectsForeignTail, tailMergeRejectsForeignMid,
}}));
"""
        out = self._run_jsc(harness)
        self.assertEqual(out["barrierProfile"], "agy")
        self.assertEqual(out["leaksDuringSwitch"]["domCount"], 0)
        self.assertEqual(out["leaksDuringSwitch"]["permSize"], 0)
        self.assertEqual(out["leaksDuringSwitch"]["applyStatusCalls"], 0)
        self.assertEqual(out["leaksDuringSwitch"]["stillSwitchingTo"], "agy")
        self.assertEqual(out["afterTargetSnap"]["switchingToProfile"], "")
        self.assertEqual(out["afterTargetSnap"]["currentProfile"], "agy")
        self.assertEqual(out["afterTargetSnap"]["currentSessionId"], "a1")
        self.assertEqual(out["afterTargetSnap"]["itemIds"], ["a_1"])
        self.assertEqual(out["itemsAfterOtherSidEvent"], ["a_1"])
        self.assertEqual(out["permsAfterOtherSidEvent"], 0)
        self.assertTrue(out["tailMergeContiguous"])
        self.assertFalse(out["tailMergeRejectsForeignTail"])
        self.assertFalse(out["tailMergeRejectsForeignMid"])


if __name__ == "__main__":
    unittest.main()
