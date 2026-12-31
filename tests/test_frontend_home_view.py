"""Frontend home-view protocol, persistence, fast-navigation, and isolation tests."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    if os.path.isfile(jsc):
        return jsc
    return shutil.which("jsc") or ""


def _run_jsc(script: str) -> dict:
    jsc = _find_jsc()
    if not jsc:
        raise unittest.SkipTest("JavaScriptCore (jsc) not available")
    res = subprocess.run([jsc, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(res.stdout.strip())


class FrontendHomeViewProtocolTest(unittest.TestCase):
    def _base_env_js(self) -> str:
        return """
const window = globalThis;
class URLSearchParams {
  constructor(init = '') {
    this._p = [];
    String(init || '').replace(/^\\?/, '').split('&').filter(Boolean).forEach((pair) => {
      const [k, v = ''] = pair.split('=');
      this._p.push([decodeURIComponent(k), decodeURIComponent(v)]);
    });
  }
  get(k) { const f = this._p.find(([x]) => x === k); return f ? f[1] : null; }
  set(k, v) { const i = this._p.findIndex(([x]) => x === k); if (i >= 0) this._p[i][1] = String(v); else this._p.push([String(k), String(v)]); }
  toString() { return this._p.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&'); }
}
window.__VIBEONE_ZH_TO_EN = {};
function makeStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    _map: m,
  };
}
window.sessionStorage = makeStorage();
window.localStorage = makeStorage();
const historyCalls = [];
const history = { replaceState: (...a) => historyCalls.push(a) };
const location = { search: '', pathname: '/' };
const listeners = {};
const document = {
  visibilityState: 'visible',
  getElementById: (id) => dom[id] || null,
  addEventListener: (ev, fn) => { listeners[ev] = fn; },
  createElement: () => ({
    className: '', title: '', innerHTML: '', textContent: '', children: [],
    setAttribute() {}, addEventListener() {}, appendChild(c) { this.children.push(c); },
  }),
};
window.addEventListener = () => {};
function makeClassList(initial = []) {
  const s = new Set(initial);
  return {
    add: (...c) => c.forEach((x) => s.add(x)),
    remove: (...c) => c.forEach((x) => s.delete(x)),
    toggle: (c, v) => { if (v === undefined) { if (s.has(c)) s.delete(c); else s.add(c); } else if (v) s.add(c); else s.delete(c); },
    contains: (c) => s.has(c),
  };
}
function makeEl(id, initCls = []) {
  return {
    id, dataset: {}, className: '', textContent: '', innerHTML: '',
    classList: makeClassList(initCls),
    setAttribute() {}, removeAttribute() {}, addEventListener() {}, appendChild() {},
  };
}
const dom = {
  app: makeEl('app'),
  'home-view': makeEl('home-view', ['hidden']),
  'btn-sidebar-home': makeEl('btn-sidebar-home'),
  'btn-home-pick-dir': makeEl('btn-home-pick-dir'),
};
const els = {
  authOverlay: makeEl('auth-overlay', ['hidden']),
  offlineOverlay: makeEl('offline-overlay', ['hidden']),
  connDot: makeEl('conn-dot'),
  sessionTitle: makeEl('session-title'),
  busyBadge: makeEl('busy-badge', ['hidden']),
  bgTasksBadge: makeEl('bg-tasks-badge', ['hidden']),
  headerError: makeEl('header-error', ['hidden']),
  homeView: dom['home-view'],
  btnSidebarHome: dom['btn-sidebar-home'],
  btnHomePickDir: dom['btn-home-pick-dir'],
  sidebarSearch: { value: '' },
  sidebarSessions: makeEl('sidebar-sessions'),
  settingsModal: null,
};
const state = {
  ws: null,
  booted: false,
  manualClose: false,
  reconnectTimer: null,
  reconnectDelay: 1000,
  heartbeatTimer: null,
  pongTimer: null,
  connectTimer: null,
  stableTimer: null,
  lastWsMessageAt: 0,
  viewMode: 'home',
  switchingToView: '',
  pendingSessionOpen: false,
  currentProfile: '',
  currentProfileEmail: '',
  switchingToProfile: '',
  currentSessionId: '',
  switchingToSessionId: '',
  currentWorkdir: '',
  generalWorkdir: '',
  isBusy: false,
  bgBusyCount: 0,
  bgPermCount: 0,
  items: [],
  itemsById: new Map(),
  totalItems: 0,
  itemsOffset: 0,
  hasMoreItems: false,
  loadingOlderItems: false,
  pendingPermissions: new Map(),
  queuedPrompts: [],
  queuedPromptsOwner: '',
  sessionsCache: [],
  sessionsLoaded: false,
  archivedSessionsCache: [],
  sessionsByProfile: new Map(),
  lastSessionByProfile: new Map(),
  sidebarSearchQuery: '',
  sidebarSearchProfile: '',
  sidebarSearchHits: new Map(),
  sidebarSearchLoading: false,
  batchArchiveDir: null,
  batchSelectedIds: new Set(),
  collapsedDirs: new Set(),
  expandedDirs: new Set(),
};
const pushState = { pendingDeepLinkSid: '', pendingDeepLinkProfile: '' };
const WebSocket = { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 };
const openedPaths = [];
const wsSent = [];
const toasts = [];
let renderedAllCalls = 0;
let cachedViewCount = 0;
let activeSocket = null;
function openVibeSocket(path) {
  openedPaths.push(path);
  activeSocket = {
    readyState: WebSocket.OPEN,
    send(raw) { wsSent.push(JSON.parse(raw)); },
    close() { this.readyState = WebSocket.CLOSED; },
  };
  return activeSocket;
}
function setTimeout() { return 1; }
function clearTimeout() {}
function setInterval() { return 1; }
function clearInterval() {}
function showToast(msg, isErr) { toasts.push({ msg, isErr: Boolean(isErr) }); }
function applyStatus(s) {
  if (s.current_profile) state.currentProfile = s.current_profile;
  if (s.session_id) state.currentSessionId = s.session_id;
  if (s.workdir) state.currentWorkdir = s.workdir;
  state.isBusy = Boolean(s.is_busy);
}
function applyUsage() {}
function renderAllItems(items) { renderedAllCalls += 1; state.items = items || []; }
function renderPermissions() {}
function renderSidebarSessions() {}
function loadSidebarSessions() {}
function isSidebarSessionsVisible() { return true; }
function renderProfileHeader() {}
function renderProfileList() {}
function loadProfiles() {}
function resetFullTextSearchState() {}
function updateComposerActionButton() {}
function clearQueuedPrompts() { state.queuedPrompts = []; }
function clearQuotedReply() {}
function renderTypingIndicator() {}
function resetChatCanvasForHome() { state.items = []; state.itemsById.clear(); }
function cacheCurrentSessionView() { cachedViewCount += 1; }
function showAuthOverlay() {}
function checkAuthAndBoot() {}
function collapseCompletedProcessGroups() {}
function handleOpenSessionDeepLink(sid, prof) { toasts.push({ deepLink: `${prof}:${sid}` }); }
function isStaleSwitchSnapshot(snap) {
  if (state.switchingToProfile && snap.current_profile && snap.current_profile !== state.switchingToProfile) return true;
  if (state.switchingToSessionId && snap.session_id && snap.session_id !== state.switchingToSessionId) return true;
  return false;
}
"""

    def test_initial_home_restore_and_multi_tab_isolation(self):
        home_view_js = (ROOT / "static" / "app-home-view.js").read_text(encoding="utf-8")
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        out = _run_jsc(f"""
{self._base_env_js()}
{home_view_js}
{ws_js}
// 1. Fresh tab connects with view=home and NO session param
connectWs();
const firstWsPath = openedPaths[0];
// Server acknowledges home
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'view_state', data: {{ mode: 'home', current_profile: 'agy2', reason: '', connected: true, bg_busy_count: 2 }} }}) }});
const homeAfterAck = state.viewMode === 'home' && dom.app.classList.contains('is-home-view');
const bgAfterAck = state.bgBusyCount;
const localHasView = window.localStorage._map.size;

// 2. Unsolicited snapshot while on home MUST NOT auto-open a session
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'agy2', session_id: 's-unsolicited', items: [{{ id: 'i1', type: 'assistant', text: 'hi' }}] }} }}) }});
const stayedHomeAfterUnsolicited = state.viewMode === 'home' && state.currentSessionId === '' && renderedAllCalls === 0;

// 3. Explicit open via switch_session -> snapshot opens session and persists to sessionStorage only
sendWs({{ type: 'switch_session', session_id: 's-explicit' }});
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'agy2', session_id: 's-explicit', items: [{{ id: 'i2', type: 'user', text: 'hello' }}] }} }}) }});
const openedExplicit = state.viewMode === 'session' && state.currentSessionId === 's-explicit' && renderedAllCalls === 1;
const localStillEmpty = window.localStorage._map.size === 0;

// 4. Reload same tab (same sessionStorage, fresh in-memory state) restores view=session&session=s-explicit
state.ws = null; state.booted = false; state.viewMode = 'home'; state.currentSessionId = ''; state.currentProfile = '';
connectWs();
const reloadWsPath = openedPaths[1];

// 5. New tab (fresh sessionStorage) starts on view=home despite Tab A's session
window.sessionStorage = makeStorage();
state.ws = null; state.booted = false; state.viewMode = 'home'; state.currentSessionId = ''; state.currentProfile = '';
connectWs();
const newTabWsPath = openedPaths[2];

print(JSON.stringify({{
  firstWsPath, homeAfterAck, bgAfterAck, localHasView,
  stayedHomeAfterUnsolicited, openedExplicit, localStillEmpty,
  reloadWsPath, newTabWsPath,
}}));
""")
        self.assertEqual(out["firstWsPath"], "/ws?view=home")
        self.assertTrue(out["homeAfterAck"])
        self.assertEqual(out["bgAfterAck"], 2)
        self.assertEqual(out["localHasView"], 0)
        self.assertTrue(out["stayedHomeAfterUnsolicited"])
        self.assertTrue(out["openedExplicit"])
        self.assertTrue(out["localStillEmpty"])
        self.assertEqual(out["reloadWsPath"], "/ws?view=session&profile=agy2&session=s-explicit")
        self.assertEqual(out["newTabWsPath"], "/ws?view=home")

    def test_removal_invalid_fast_navigation_and_transient_failure(self):
        home_view_js = (ROOT / "static" / "app-home-view.js").read_text(encoding="utf-8")
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        out = _run_jsc(f"""
{self._base_env_js()}
{home_view_js}
{ws_js}
connectWs();
// Enter explicit session s1
sendWs({{ type: 'switch_session', session_id: 's1' }});
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'agy2', session_id: 's1', items: [] }} }}) }});

// Transient error toast retains target session s1
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'toast', data: {{ level: 'error', message: 'temporary timeout' }} }}) }});
const retainedAfterToast = state.viewMode === 'session' && state.currentSessionId === 's1';

// Transient WS close retains target session s1 and reconnects with view=session&session=s1
activeSocket.onclose({{ code: 1006, reason: 'network' }});
const retainedAfterClose = state.viewMode === 'session' && state.currentSessionId === 's1';
connectWs();
const reconnectPath = openedPaths[1];

// Fast nav: click Home -> stale snapshot for s1 MUST be ignored
goHome();
const sentGoHome = wsSent[wsSent.length - 1];
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'agy2', session_id: 's1', items: [] }} }}) }});
const ignoredStaleSnap = state.viewMode === 'home' && state.currentSessionId === '';

// Fast nav: click s2 while go_home ack is in flight -> stale view_state (reason='') MUST be ignored
sendWs({{ type: 'switch_session', session_id: 's2' }});
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'view_state', data: {{ mode: 'home', current_profile: 'agy2', reason: '' }} }}) }});
const ignoredStaleHomeAck = state.switchingToSessionId === 's2';

// Confirmed invalid target s2 -> returns to home and shows error toast
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'view_state', data: {{ mode: 'home', current_profile: 'agy2', reason: 'invalid', session_id: 's2' }} }}) }});
const invalidToHome = state.viewMode === 'home' && state.currentSessionId === '' && state.switchingToSessionId === '';
const invalidToast = toasts[toasts.length - 1]?.msg || '';

// Open s3 then server sends removed -> returns to home without caching removed session
const cacheBeforeRemoved = cachedViewCount;
sendWs({{ type: 'switch_session', session_id: 's3' }});
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'agy2', session_id: 's3', items: [] }} }}) }});
activeSocket.onmessage({{ data: JSON.stringify({{ type: 'view_state', data: {{ mode: 'home', current_profile: 'agy2', reason: 'removed', session_id: 's3' }} }}) }});
const removedToHome = state.viewMode === 'home' && state.currentSessionId === '' && cachedViewCount === cacheBeforeRemoved;

print(JSON.stringify({{
  retainedAfterToast, retainedAfterClose, reconnectPath,
  sentGoHome, ignoredStaleSnap, ignoredStaleHomeAck,
  invalidToHome, invalidToast, removedToHome,
}}));
""")
        self.assertTrue(out["retainedAfterToast"])
        self.assertTrue(out["retainedAfterClose"])
        self.assertEqual(out["reconnectPath"], "/ws?view=session&profile=agy2&session=s1")
        self.assertEqual(out["sentGoHome"], {"type": "go_home"})
        self.assertTrue(out["ignoredStaleSnap"])
        self.assertTrue(out["ignoredStaleHomeAck"])
        self.assertTrue(out["invalidToHome"])
        self.assertEqual(out["invalidToast"], "目标会话不存在或已不可用")
        self.assertTrue(out["removedToHome"])

    def test_profile_switch_handoff_push_deeplink_and_sidebar_no_highlight_on_home(self):
        home_view_js = (ROOT / "static" / "app-home-view.js").read_text(encoding="utf-8")
        profiles_js = (ROOT / "static" / "app-profiles.js").read_text(encoding="utf-8")
        handoff_js = (ROOT / "static" / "app-handoff.js").read_text(encoding="utf-8")
        sidebar_js = (ROOT / "static" / "app-sidebar.js").read_text(encoding="utf-8")
        out = _run_jsc(f"""
{self._base_env_js()}
function $(id) {{ return null; }}
function escapeHtml(s) {{ return String(s || ''); }}
function normalizeDirKey(p) {{ return String(p || '').replace(/\\/+$/, '') || '/'; }}
function basenamePath(p) {{ return String(p || '').split('/').filter(Boolean).pop() || '/'; }}
function parentPathHint() {{ return ''; }}
function formatRelativeTime() {{ return ''; }}
function updateArchivedBadge() {{}}
function closeSidebar() {{}}
function exitBatchArchiveMode() {{}}
function syncCurrentSession() {{}}
function apiFetch() {{ return Promise.resolve({{ ok: true, json: () => Promise.resolve({{ profiles: state.profiles }}) }}); }}
function sendWs(m) {{ wsSent.push(m); return true; }}
function persistCurrentView() {{ persistTabViewState(); }}
function showSessionSwitchPlaceholder() {{}}
function restoreCachedSessionView() {{ return false; }}
let sidebarCurrentFlags = [];
function renderSidebarRunningSection(groups, dirNameCounts, getSessionActivity) {{
  sidebarCurrentFlags = [];
  groups.forEach((g) => g.sessions.forEach((s) => sidebarCurrentFlags.push({{ id: s.session_id, isCurrent: getSessionActivity(s).isCurrent }})));
}}
state.ws = {{ readyState: 1 }};
state.currentProfile = 'agy2';
state.currentSessionId = 's-agy';
state.viewMode = 'session';
state.profiles = [
  {{ name: 'agy2', backend: 'agy', email: 'a@example.com', logged_in: true, warm: true, is_current: true }},
  {{ name: 'codex', backend: 'codex', email: 'c@example.com', logged_in: true, warm: true, is_current: false }},
];
{home_view_js}
{profiles_js}
{handoff_js}
{sidebar_js}
// Persist agy2 session, then switch to codex (never visited -> view:'home')
persistTabViewState({{ mode: 'session', profile: 'agy2', session_id: 's-agy' }});
switchProfile('codex');
const switchToCodexPayload = wsSent[wsSent.length - 1];
const codexViewMode = state.viewMode;

// On home, sidebar MUST NOT highlight any session even if server says is_current: true
state.sessionsCache = [{{ session_id: 's-cdx-1', cwd: '/tmp/p', title: 'X', updated_at: 10, is_current: true }}];
renderSidebarSessions({{ force: true }});
const homeSidebarHighlights = sidebarCurrentFlags.filter((x) => x.isCurrent).length;

// Switch back to agy2 -> restores explicit s-agy with view:'session'
switchProfile('agy2');
const switchBackAgyPayload = wsSent[wsSent.length - 1];

// Explicit cross-profile handoff navigation sends view:'session' + session_id
navigateToProfileSession('codex', 's-handoff', {{ workdir: '/tmp/p', title: 'H' }});
const handoffPayload = wsSent[wsSent.length - 1];

// Push deep link builds /ws?view=session&profile=codex&session=s-push
pushState.pendingDeepLinkSid = 's-push';
pushState.pendingDeepLinkProfile = 'codex';
const deepParams = buildWsConnectParams().wsParams.toString();

print(JSON.stringify({{
  switchToCodexPayload, codexViewMode, homeSidebarHighlights,
  switchBackAgyPayload, handoffPayload, deepParams,
}}));
""")
        self.assertEqual(
            out["switchToCodexPayload"],
            {"type": "switch_profile", "profile": "codex", "view": "home"},
        )
        self.assertEqual(out["codexViewMode"], "home")
        self.assertEqual(out["homeSidebarHighlights"], 0)
        self.assertEqual(
            out["switchBackAgyPayload"],
            {"type": "switch_profile", "profile": "agy2", "view": "session", "session_id": "s-agy"},
        )
        self.assertEqual(
            out["handoffPayload"],
            {"type": "switch_profile", "profile": "codex", "view": "session", "session_id": "s-handoff"},
        )
        self.assertEqual(out["deepParams"], "view=session&profile=codex&session=s-push")

    def test_legacy_v1_migration_reset_and_send_ws_pending_guards(self):
        home_view_js = (ROOT / "static" / "app-home-view.js").read_text(encoding="utf-8")
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        gen_js = (ROOT / "static" / "app-general-session.js").read_text(encoding="utf-8")
        out = _run_jsc(f"""
{self._base_env_js()}
function $(id) {{ return null; }}
function normalizeDirKey(p) {{ return String(p || '').replace(/\\/+$/, '') || '/'; }}
function basenamePath(p) {{ return String(p || '').split('/').filter(Boolean).pop() || '/'; }}
function closeSidebar() {{}}
function closeDirModal() {{}}
{home_view_js}
{ws_js}
{gen_js}
// 1. Legacy v1 in localStorage migrates when v2 is absent
window.localStorage.setItem('vibeone_client_view_v1', JSON.stringify({{ profile: 'agy2', session_id: 's-legacy' }}));
const migratedFromLocal = readTabViewState();

// 2. Explicit v2 home wins even when legacy v1 is still present
window.sessionStorage.setItem('vibeone_tab_view_v2', JSON.stringify({{ mode: 'home', profile: 'agy2', session_id: '', byProfile: {{ agy2: {{ mode: 'home', session_id: '' }} }} }}));
const v2HomeWins = readTabViewState();

// 3. clearTabViewState removes both v2 and legacy v1 (no leak across device/account resets)
clearTabViewState();
const afterReset = readTabViewState();
const legacyCleared = !window.sessionStorage.getItem('vibeone_client_view_v1') && !window.localStorage.getItem('vibeone_client_view_v1');

// 4. Failed sendWs (closed socket) does NOT leave stale pendingSessionOpen / switchingToView
let markCount = 0;
const origMark = markPendingSessionOpen;
markPendingSessionOpen = function(...args) {{ markCount += 1; return origMark(...args); }};
state.ws = {{ readyState: WebSocket.CLOSED }};
state.viewMode = 'home';
state.pendingSessionOpen = false;
state.switchingToView = '';
requestNewGeneralSession();
const afterFailedNew = {{ pending: state.pendingSessionOpen, swView: state.switchingToView, markCount }};

// 5. Successful sendWs marks pendingSessionOpen exactly once (no duplicate calls)
connectWs();
const okNew = sendWs({{ type: 'new_session', general: true }});
const afterOkNew = {{ okNew, pending: state.pendingSessionOpen, swView: state.switchingToView, markCount }};

// 6. goHome() while pendingSessionOpen=true (no sid yet) sends go_home and clears stale switchingToProfile
state.viewMode = 'home';
state.currentSessionId = '';
state.switchingToSessionId = '';
state.pendingSessionOpen = true;
state.switchingToProfile = 'codex';
wsSent.length = 0;
goHome();
const goHomeWhilePending = {{
  sent: wsSent[wsSent.length - 1] || null,
  pending: state.pendingSessionOpen,
  swProf: state.switchingToProfile,
  swView: state.switchingToView,
}};

// 7. reportClientVisibility sends visibility cleanly on open socket without ReferenceError
wsSent.length = 0;
reportClientVisibility();
const visPayload = wsSent[wsSent.length - 1] || null;

print(JSON.stringify({{
  migratedFromLocal, v2HomeWins, afterReset, legacyCleared,
  afterFailedNew, afterOkNew, goHomeWhilePending, visPayload,
}}));
""")
        self.assertEqual(out["migratedFromLocal"]["mode"], "session")
        self.assertEqual(out["migratedFromLocal"]["profile"], "agy2")
        self.assertEqual(out["migratedFromLocal"]["session_id"], "s-legacy")
        self.assertEqual(out["v2HomeWins"]["mode"], "home")
        self.assertEqual(out["v2HomeWins"]["session_id"], "")
        self.assertEqual(out["afterReset"]["mode"], "home")
        self.assertEqual(out["afterReset"]["session_id"], "")
        self.assertTrue(out["legacyCleared"])
        self.assertEqual(out["afterFailedNew"], {"pending": False, "swView": "", "markCount": 0})
        self.assertEqual(out["afterOkNew"], {"okNew": True, "pending": True, "swView": "session", "markCount": 1})
        self.assertEqual(
            out["goHomeWhilePending"],
            {"sent": {"type": "go_home"}, "pending": False, "swProf": "", "swView": "home"},
        )
        self.assertEqual(out["visPayload"], {"type": "client_visibility", "visible": True})


if __name__ == "__main__":
    unittest.main()
