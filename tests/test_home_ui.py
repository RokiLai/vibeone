"""UI structure, scoped styling, i18n, and interaction tests for Home View."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-secret-token")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibeone.routes.static_assets import (  # noqa: E402
    _APP_SCRIPT_FILES,
    _STATIC_MEDIA_TYPES,
    get_app_js_bundle,
    render_index_html,
)


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    if os.path.isfile(jsc):
        return jsc
    return shutil.which("jsc") or ""


def _jsc_url_and_dom_prelude() -> str:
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
function makeStorage(seed = []) {
  const m = new Map(seed);
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
  };
}
function makeEl(id, initCls = [], handlers = null) {
  const cls = new Set(initCls), attrs = {};
  return {
    id, disabled: false, inert: false, dataset: {}, style: {}, className: '', textContent: '', innerHTML: '',
    classList: {
      add(...c) { c.forEach((x) => cls.add(x)); }, remove(...c) { c.forEach((x) => cls.delete(x)); },
      toggle(c, v) { if (v) cls.add(c); else cls.delete(c); }, contains: (c) => cls.has(c),
    },
    setAttribute(k, v) { attrs[k] = String(v); }, removeAttribute(k) { delete attrs[k]; },
    getAttribute(k) { return attrs[k] ?? null; },
    addEventListener(ev, fn) { if (handlers) handlers[`${id}:${ev}`] = fn; },
    replaceChildren() {}, append() {},
  };
}
"""


class HomeUiTest(unittest.TestCase):
    def test_sidebar_requests_explicit_home_without_session(self):
        source = (ROOT / "static/app-sidebar-actions.js").read_text(encoding="utf-8")
        loader = source[source.index("async function _doLoadSidebarSessions"):source.index("function loadSidebarSessions(")]
        script = """
        const state = {viewMode: 'home', currentProfile: 'agy', currentSessionId: 'old'};
        let _sessionsLoadInFlight, _sessionsLoadAbort, _sessionsLoadProfile, _sessionsDirty, _sessionsLoadQueued;
        class URLSearchParams {
          constructor() { this.params = []; }
          set(k, v) { this.params.push(k + '=' + v); }
          toString() { return this.params.join('&'); }
        }
        async function apiFetch(url) { print(url); return {ok:false}; }
        """ + loader + """
        _doLoadSidebarSessions().then(() => {
          state.viewMode = 'session';
          return _doLoadSidebarSessions();
        });
        """
        output = subprocess.check_output([_find_jsc(), "-e", script], text=True)
        self.assertEqual(output.splitlines(), [
            "/api/sessions?profile=agy&view=home",
            "/api/sessions?profile=agy&session_id=old",
        ])

    def test_assembled_html_includes_home_template_and_scoped_styles(self):
        html = render_index_html()
        self.assertNotIn("<!-- INCLUDE:", html)
        for marker in (
            'id="vibeone-home-style"',
            'id="home-view"',
            'id="btn-home-new-general"',
            'id="btn-home-pick-dir"',
            'id="btn-home-open-sidebar"',
            'id="btn-sidebar-home"',
            'id="header-actions-wrap"',
            'id="chat-stage"',
            'id="composer-footer"',
            ">VibeOne</h1>",
            "新建通用对话",
            "选择项目目录",
            "查看已有会话",
            "首页",
            'title="返回首页"',
            'title="点击强制刷新页面"',
        ):
            self.assertIn(marker, html)
        self.assertRegex(html, r'id="btn-brand-reload"[^>]*title="点击强制刷新页面"')
        self.assertRegex(html, r'id="btn-sidebar-home"[^>]*title="返回首页"')
        self.assertLess(
            html.index('id="btn-sidebar-home"'),
            html.index('id="btn-sidebar-refresh"'),
        )
        self.assertLess(
            html.index('id="btn-sidebar-home"'),
            html.index('id="sidebar-actions-section"'),
        )

        # Mobile-only sidebar shortcut, .hidden override, and short-landscape centering
        self.assertRegex(html, r'id="btn-home-open-sidebar"[^>]*lg:hidden')
        self.assertIn(".home-btn.hidden { display: none; }", html)
        self.assertIn("#btn-home-open-sidebar { display: none; }", html)
        self.assertIn("margin: auto;", html)

        # Scoped CSS hides session chrome on home while preserving sidebar & global badges
        for hidden_sel in (
            "#app.is-home-view #session-title",
            "#app.is-home-view #header-dir",
            "#app.is-home-view #busy-badge",
            "#app.is-home-view #header-actions-wrap",
            "#app.is-home-view #chat-stage",
            "#app.is-home-view #permission-bar",
            "#app.is-home-view #composer-footer",
            "#app.is-home-view #collab-links",
        ):
            self.assertIn(hidden_sel, html)
        self.assertNotIn("#app.is-home-view #sidebar", html)
        self.assertNotIn("#app.is-home-view #bg-tasks-badge", html)
        self.assertNotIn("#app.is-home-view #btn-sidebar-open", html)

    def test_manifest_and_bundle_register_home_scripts_in_order(self):
        self.assertIn("app-home-view.js", _APP_SCRIPT_FILES)
        self.assertIn("app-home.js", _APP_SCRIPT_FILES)
        self.assertLess(
            _APP_SCRIPT_FILES.index("app-bootstrap.js"),
            _APP_SCRIPT_FILES.index("app-home-view.js"),
        )
        self.assertLess(
            _APP_SCRIPT_FILES.index("app-home-view.js"),
            _APP_SCRIPT_FILES.index("app-websocket.js"),
        )
        self.assertLess(
            _APP_SCRIPT_FILES.index("app-picker-events.js"),
            _APP_SCRIPT_FILES.index("app-home.js"),
        )
        self.assertIn("app-home-view.js", _STATIC_MEDIA_TYPES)
        self.assertIn("app-home.js", _STATIC_MEDIA_TYPES)

        bundle_bytes, _ = get_app_js_bundle()
        bundle_text = bundle_bytes.decode("utf-8")
        self.assertIn("/* === app-home-view.js === */", bundle_text)
        self.assertIn("/* === app-home.js === */", bundle_text)

    def test_home_bilingual_i18n_and_button_bindings(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        dict_js = (ROOT / "static" / "app-i18n-dict.js").read_text(encoding="utf-8")
        home_view_js = (ROOT / "static" / "app-home-view.js").read_text(encoding="utf-8")
        picker_js = (ROOT / "static" / "app-picker-events.js").read_text(encoding="utf-8")
        brand_slice = picker_js[picker_js.index("try { sessionStorage.removeItem('vibeone_reopen_sidebar');"):picker_js.index("$('btn-dir-close')")]
        home_js = (ROOT / "static" / "app-home.js").read_text(encoding="utf-8")
        harness = f"""
{_jsc_url_and_dom_prelude()}
{dict_js}
const sessionStorage = window.sessionStorage = makeStorage([['vibeone_reopen_sidebar', '1']]);
let reloads = 0, cacheDeletes = 0, swUpdates = 0, cacheFail = false, swFail = false;
const navigator = window.navigator = {{
  onLine: true,
  serviceWorker: {{ getRegistration: async () => ({{ update: async () => {{ swUpdates += 1; if (swFail) throw new Error('sw fail'); }} }}) }},
}};
const caches = window.caches = {{
  keys: async () => {{ if (cacheFail) throw new Error('cache fail'); return ['v4']; }},
  open: async () => ({{ delete: async (u) => {{ if (u === '/') cacheDeletes += 1; return true; }} }}),
}};
const location = window.location = {{ search: '', reload() {{ reloads += 1; }} }};
const calls = [], handlers = {{}};
const dom = {{
  app: makeEl('app', [], handlers), sidebar: makeEl('sidebar', ['-translate-x-full'], handlers),
  'sidebar-backdrop': makeEl('sidebar-backdrop', ['hidden'], handlers), 'home-view': makeEl('home-view', [], handlers),
  'btn-home-new-general': makeEl('btn-home-new-general', [], handlers), 'btn-home-pick-dir': makeEl('btn-home-pick-dir', [], handlers),
  'btn-home-open-sidebar': makeEl('btn-home-open-sidebar', [], handlers), 'btn-sidebar-home': makeEl('btn-sidebar-home', [], handlers),
  'btn-brand-reload': makeEl('btn-brand-reload', [], handlers),
}};
const document = {{ getElementById: (id) => dom[id] || null }};
const $ = (id) => dom[id] || null;
const els = {{
  sidebar: dom.sidebar, sidebarBackdrop: dom['sidebar-backdrop'], homeView: dom['home-view'],
  btnSidebarHome: dom['btn-sidebar-home'], btnHomeNewGeneral: dom['btn-home-new-general'],
  btnHomePickDir: dom['btn-home-pick-dir'], btnHomeOpenSidebar: dom['btn-home-open-sidebar'],
}};
const state = {{
  viewMode: 'home', currentProfile: 'agy2', currentSessionId: '', currentWorkdir: '',
  switchingToSessionId: '', switchingToProfile: '', switchingToView: '',
  pendingSessionOpen: false, lastSessionByProfile: new Map(), pendingPermissions: new Map(),
}};
function setTimeout() {{ return 1; }}
function requestNewGeneralSession() {{ calls.push('new-general'); }}
function openDirModal(p) {{ calls.push(`pick-dir:${{p}}`); }}
function openSidebar() {{ calls.push('open-sidebar'); }}
function closeSidebar() {{ calls.push('close-sidebar'); }}
function sendWs(m) {{ calls.push(`ws:${{m.type}}`); return true; }}
function renderSidebarSessions() {{}}
{home_view_js}
{brand_slice}
{home_js}
(async () => {{
  const initialIsHome = dom.app.classList.contains('is-home-view') && !dom['home-view'].classList.contains('hidden');
  const staleSidebarFlagCleared = sessionStorage.getItem('vibeone_reopen_sidebar') === null && dom.sidebar.classList.contains('-translate-x-full');
  handlers['btn-home-new-general:click']();
  handlers['btn-home-pick-dir:click']();
  handlers['btn-home-open-sidebar:click']();
  state.viewMode = 'session'; state.currentSessionId = 's1';
  handlers['btn-sidebar-home:click']();
  const afterHomeBtn = readTabViewState();

  dom.sidebar.classList.remove('-translate-x-full');
  state.viewMode = 'session'; state.currentProfile = 'codex'; state.currentSessionId = 's2';
  await handlers['btn-brand-reload:click']();
  const afterChatReload = {{
    tab: readTabViewState(), reloads, cacheDeletes, swUpdates,
    disabled: dom['btn-brand-reload'].disabled, reopenFlag: sessionStorage.getItem('vibeone_reopen_sidebar'),
  }};

  state.viewMode = 'home'; state.currentProfile = 'codex'; state.currentSessionId = '';
  persistTabViewState({{ mode: 'home', profile: 'codex', session_id: '' }});
  cacheFail = true;
  await handlers['btn-brand-reload:click']();
  const afterHomeReload = {{ tab: readTabViewState(), reloads }};

  persistTabViewState({{ mode: 'session', profile: 'agy2', session_id: 's-offline' }});
  state.viewMode = 'session'; state.currentProfile = ''; state.currentSessionId = '';
  navigator.onLine = false; swFail = true;
  const deletesBeforeOffline = cacheDeletes;
  await handlers['btn-brand-reload:click']();
  const afterOfflineReload = {{ tab: readTabViewState(), reloads, cacheSkippedOffline: cacheDeletes === deletesBeforeOffline }};

  print(JSON.stringify({{
    initialIsHome, staleSidebarFlagCleared, calls, afterHomeBtn, afterChatReload, afterHomeReload, afterOfflineReload,
    i18n: {{
      forceReload: window.__VIBEONE_ZH_TO_EN['点击强制刷新页面'], home: window.__VIBEONE_ZH_TO_EN['首页'],
      backHome: window.__VIBEONE_ZH_TO_EN['返回首页'], pickDir: window.__VIBEONE_ZH_TO_EN['选择项目目录'],
      viewSessions: window.__VIBEONE_ZH_TO_EN['查看已有会话'], subtitle: window.__VIBEONE_ZH_TO_EN['选择项目目录或直接开始通用对话'],
      invalid: window.__VIBEONE_ZH_TO_EN['目标会话不存在或已不可用'], removed: window.__VIBEONE_ZH_TO_EN['当前会话已被移除'],
      archiveHint: window.__VIBEONE_ZH_TO_EN['（包含当前会话，将返回首页）'],
    }},
  }}));
}})().catch((e) => print(JSON.stringify({{ __err: `${{e}} @ ${{e && e.stack}}` }})));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertNotIn("__err", out, out.get("__err"))
        self.assertTrue(out["initialIsHome"])
        self.assertTrue(out["staleSidebarFlagCleared"])
        self.assertEqual(out["calls"], ["new-general", "pick-dir:", "open-sidebar", "close-sidebar", "ws:go_home"])
        self.assertEqual((out["afterHomeBtn"]["mode"], out["afterHomeBtn"]["session_id"]), ("home", ""))
        self.assertEqual(
            (out["afterChatReload"]["tab"]["mode"], out["afterChatReload"]["tab"]["profile"], out["afterChatReload"]["tab"]["session_id"]),
            ("session", "codex", "s2"),
        )
        self.assertEqual((out["afterChatReload"]["reloads"], out["afterChatReload"]["cacheDeletes"], out["afterChatReload"]["swUpdates"]), (1, 1, 1))
        self.assertTrue(out["afterChatReload"]["disabled"])
        self.assertIsNone(out["afterChatReload"]["reopenFlag"])
        self.assertEqual((out["afterHomeReload"]["tab"]["mode"], out["afterHomeReload"]["tab"]["session_id"], out["afterHomeReload"]["reloads"]), ("home", "", 2))
        self.assertEqual((out["afterOfflineReload"]["tab"]["mode"], out["afterOfflineReload"]["tab"]["session_id"], out["afterOfflineReload"]["reloads"]), ("session", "s-offline", 3))
        self.assertTrue(out["afterOfflineReload"]["cacheSkippedOffline"])
        self.assertEqual(out["i18n"]["forceReload"], "Tap to force reload page")
        self.assertEqual(out["i18n"]["home"], "Home")
        self.assertEqual(out["i18n"]["backHome"], "Back to Home")
        self.assertEqual(out["i18n"]["pickDir"], "Choose Project Folder")
        self.assertEqual(out["i18n"]["viewSessions"], "View Existing Sessions")
        self.assertEqual(out["i18n"]["subtitle"], "Choose a project folder or start a general chat")
        self.assertEqual(out["i18n"]["invalid"], "Target session does not exist or is unavailable")
        self.assertEqual(out["i18n"]["removed"], "Current session was removed")
        self.assertEqual(out["i18n"]["archiveHint"], " (Includes active session; will return to Home)")

    def test_hard_refresh_and_logo_reload_across_direct_relay_and_muse(self):
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")

        home_view_js = (ROOT / "static" / "app-home-view.js").read_text(encoding="utf-8")
        ws_js = (ROOT / "static" / "app-websocket.js").read_text(encoding="utf-8")
        acct_js = (ROOT / "static" / "app-account-workspace.js").read_text(encoding="utf-8")
        harness = f"""
{_jsc_url_and_dom_prelude()}
const sessionStorage = window.sessionStorage = makeStorage();
const localStorage = window.localStorage = makeStorage();
const location = window.location = {{ search: '', pathname: '/', origin: 'https://relay.test', reload() {{}} }};
const history = window.history = {{ replaceState(_s, _t, u) {{ location.search = String(u || '').includes('?') ? String(u).slice(String(u).indexOf('?')) : ''; }} }};
const dom = {{
  app: makeEl('app'), 'home-view': makeEl('home-view', ['hidden']),
  'btn-sidebar-home': makeEl('btn-sidebar-home'), 'btn-home-pick-dir': makeEl('btn-home-pick-dir'),
  'composer-card': makeEl('composer-card'), 'empty-state': makeEl('empty-state'),
}};
const document = window.document = {{
  documentElement: {{ lang: 'zh-CN' }}, body: {{ dataset: {{ vibeoneRelay: '1' }} }}, visibilityState: 'visible',
  getElementById: (id) => dom[id] || null, querySelector: (sel) => (sel === '#composer-card' ? dom['composer-card'] : null),
  createElement: () => makeEl('dyn'), addEventListener() {{}},
}};
window.addEventListener = () => {{}};
window.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN = {{}};
const els = {{
  authOverlay: makeEl('auth-overlay', ['hidden']), offlineOverlay: makeEl('offline-overlay', ['hidden']),
  connDot: makeEl('conn-dot'), sessionTitle: makeEl('session-title'),
  busyBadge: makeEl('busy-badge', ['hidden']), bgTasksBadge: makeEl('bg-tasks-badge', ['hidden']),
  headerError: makeEl('header-error', ['hidden']), homeView: dom['home-view'],
  btnSidebarHome: dom['btn-sidebar-home'], btnHomePickDir: dom['btn-home-pick-dir'],
}};
const state = {{
  ws: null, booted: false, manualClose: false, viewMode: 'home', switchingToView: '', pendingSessionOpen: false,
  currentProfile: '', switchingToProfile: '', currentSessionId: '', switchingToSessionId: '', currentWorkdir: '',
  isBusy: false, bgBusyCount: 0, bgPermCount: 0, items: [], itemsById: new Map(), totalItems: 0, itemsOffset: 0,
  hasMoreItems: false, pendingPermissions: new Map(), lastSessionByProfile: new Map(), sessionsLoaded: false,
}};
const pushState = {{ pendingDeepLinkSid: '', pendingDeepLinkProfile: '' }};
const WebSocket = {{ CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 }};
const openedWs = [], toasts = [], connectedHosts = [];
let activeSocket = null, panelOpens = 0;
let devices = [
  {{ host_id: 'h1', binding_id: 'b1', name: 'Mac1', status: 'active', online: true, client_trusted: true }},
  {{ host_id: 'h2', binding_id: 'b2', name: 'Mac2', status: 'active', online: true, client_trusted: true }},
];
function openVibeSocket(p) {{ openedWs.push(p); activeSocket = {{ readyState: 1, send() {{}}, close() {{ this.readyState = 3; }} }}; return activeSocket; }}
function setTimeout() {{ return 1; }} function clearTimeout() {{}} function setInterval() {{ return 1; }} function clearInterval() {{}}
function showToast(msg, isErr) {{ toasts.push({{ msg, isErr: Boolean(isErr) }}); }}
function showOfflineOverlay() {{}} function hideOfflineOverlay() {{}}
function applyStatus(s) {{ if (s.current_profile) state.currentProfile = s.current_profile; if (s.session_id) state.currentSessionId = s.session_id; }}
function applyUsage() {{}} function renderAllItems(it) {{ state.items = it || []; }} function renderPermissions() {{}}
function renderSidebarSessions() {{}} function loadSidebarSessions() {{}} function isSidebarSessionsVisible() {{ return true; }}
function resetChatCanvasForHome() {{ state.items = []; }}
function isStaleSwitchSnapshot(snap) {{
  if (state.switchingToProfile && snap.current_profile && snap.current_profile !== state.switchingToProfile) return true;
  if (state.switchingToSessionId && snap.session_id && snap.session_id !== state.switchingToSessionId) return true;
  return false;
}}
window.createPasskeyAccountApi = () => ({{ me: async () => ({{ sessions: [{{ session_id: 'acc1', current: true }}] }}) }});
window.createDevicesApi = () => ({{
  list: async () => ({{ devices }}),
  authorize: async (id) => ({{ ok: true, binding_id: id, host_id: devices.find((d) => d.binding_id === id).host_id }}),
}});
const VibeRelay = window.VibeRelay = {{ purgeLegacyCredentials() {{}}, disconnect() {{}}, connectAccount: async () => {{}} }};
const VibeCrypto = window.VibeCrypto = {{ generateKeypair: async () => ({{ publicKeyB64: 'k', privateJwk: {{}} }}) }};
const VibeTransport = window.VibeTransport = {{ useAccountHost: (h) => connectedHosts.push(h), useAccountMuse: () => connectedHosts.push('muse') }};
const VibeRelayUi = window.VibeRelayUi = {{ renderModeBadge() {{}} }};
const VibeRelayMuse = window.VibeRelayMuse = {{ accountStatus: async () => ({{ authenticated: true, enabled: true, context: 'a'.repeat(64) }}), useAccount: () => VibeTransport.useAccountMuse() }};
async function checkAuthAndBoot() {{ state.booted = true; connectWs(); }}
const mountAccountWorkspace = () => (0, eval)({json.dumps(acct_js)});
Object.assign(window, {{ state, els, pushState, WebSocket }});
{home_view_js}
{ws_js}
function bootFreshPage(search = '', mountRelay = false) {{
  state.ws = null; state.booted = false; state.manualClose = false;
  state.currentProfile = ''; state.switchingToProfile = ''; state.currentSessionId = '';
  state.switchingToSessionId = ''; state.switchingToView = ''; state.pendingSessionOpen = false;
  location.search = search;
  const qs = new URLSearchParams(search);
  pushState.pendingDeepLinkSid = qs.get('session') || '';
  pushState.pendingDeepLinkProfile = qs.get('profile') || '';
  const saved = readTabViewState();
  const qsView = String(qs.get('view') || '').toLowerCase();
  state.viewMode = (pushState.pendingDeepLinkSid || (qsView !== 'home' && saved.mode === 'session' && saved.session_id)) ? 'session' : 'home';
  delete window.VibeAccountWorkspace;
  if (mountRelay) {{
    mountAccountWorkspace();
    window.VibeAccountWorkspace.install(() => {{ panelOpens += 1; }}, () => {{}});
  }}
}}
(async () => {{
  persistTabViewState({{ mode: 'session', profile: 'agy2', session_id: 's-old' }});
  bootFreshPage('?view=session&session=s-push-noprof');
  connectWs();
  const directNoProfPush = openedWs.pop();
  bootFreshPage('');
  connectWs();
  const directRefreshAfterPush = openedWs.pop();

  persistTabViewState({{ mode: 'session', profile: 'agy2', session_id: 's-agy-only' }});
  bootFreshPage('');
  state.currentProfile = 'codex';
  connectWs();
  const crossProfNoLeak = openedWs.pop();

  sessionStorage.setItem('vibeone_account_target_v2', 'b1');
  localStorage.setItem('vibeone_account_target_v2', 'b2');
  persistTabViewState({{ mode: 'session', profile: 'codex', session_id: 's-b1-chat' }});
  bootFreshPage('', true);
  await window.VibeAccountWorkspace.restore();
  const relayDeviceRefreshWs = openedWs.pop();
  const relayDeviceHost = connectedHosts.pop();

  devices[0].online = false;
  panelOpens = 0;
  bootFreshPage('', true);
  await window.VibeAccountWorkspace.restore();
  const noFallbackWhenB1Offline = {{ wsCount: openedWs.length, hostCount: connectedHosts.length, panelOpens }};
  await window.VibeAccountWorkspace.connect(devices[1], window.createDevicesApi(), () => false);
  const manualPickB2Ws = openedWs.pop();
  devices[0].online = true;

  devices[1].online = false;
  panelOpens = 0;
  bootFreshPage('?device=h2&profile=codex&session=s-b2-push&view=session', true);
  await window.VibeAccountWorkspace.restore();
  const offlinePushNoFallback = {{ wsCount: openedWs.length, panelOpens }};
  devices[1].online = true;

  sessionStorage.setItem('vibeone_account_target_v2', 'muse');
  persistTabViewState({{ mode: 'session', profile: 'muse', session_id: 'thread_ok' }});
  bootFreshPage('', true);
  await window.VibeAccountWorkspace.restore();
  const museValidRefreshWs = openedWs.pop();
  activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'muse', backend: 'muse', session_id: 'thread_ok', connected: true, items: [{{ id: 'm1', type: 'user', text: 'hi' }}] }} }}) }});
  const museValidRestored = state.viewMode === 'session' && state.currentSessionId === 'thread_ok';

  goHome();
  syncStateBeforeForceReload();
  bootFreshPage('', true);
  await window.VibeAccountWorkspace.restore();
  const museHomeRefreshWs = openedWs.pop();
  activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'muse', backend: 'muse', session_id: 'thread_ok', connected: true, items: [] }} }}) }});
  const museHomeStayedHome = state.viewMode === 'home' && state.currentSessionId === '' && readTabViewState().mode === 'home';

  persistTabViewState({{ mode: 'session', profile: 'muse', session_id: 'thread_deleted' }});
  bootFreshPage('', true);
  await window.VibeAccountWorkspace.restore();
  const museInvalidRefreshWs = openedWs.pop();
  activeSocket.onmessage({{ data: JSON.stringify({{ type: 'snapshot', data: {{ current_profile: 'muse', backend: 'muse', session_id: 'thread_other', connected: true, items: [] }} }}) }});
  const museInvalidReturnedHome = state.viewMode === 'home' && state.currentSessionId === '' && readTabViewState().mode === 'home';
  const museInvalidToast = toasts[toasts.length - 1]?.msg || '';

  print(JSON.stringify({{
    directNoProfPush, directRefreshAfterPush, crossProfNoLeak,
    relayDeviceRefreshWs, relayDeviceHost, noFallbackWhenB1Offline, manualPickB2Ws,
    offlinePushNoFallback, museValidRefreshWs, museValidRestored,
    museHomeRefreshWs, museHomeStayedHome, museInvalidRefreshWs, museInvalidReturnedHome, museInvalidToast,
  }}));
}})().catch((e) => print(JSON.stringify({{ __err: `${{e}} @ ${{e && e.stack}}` }})));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertNotIn("__err", out, out.get("__err"))
        self.assertEqual(out["directNoProfPush"], "/ws?view=session&session=s-push-noprof")
        self.assertEqual(out["directRefreshAfterPush"], "/ws?view=session&session=s-push-noprof")
        self.assertEqual(out["crossProfNoLeak"], "/ws?view=home&profile=codex")
        self.assertEqual(out["relayDeviceRefreshWs"], "/ws?view=session&profile=codex&session=s-b1-chat")
        self.assertEqual(out["relayDeviceHost"], "h1")
        self.assertEqual(out["noFallbackWhenB1Offline"], {"wsCount": 0, "hostCount": 0, "panelOpens": 1})
        self.assertEqual(out["manualPickB2Ws"], "/ws?view=home")
        self.assertEqual(out["offlinePushNoFallback"], {"wsCount": 0, "panelOpens": 1})
        self.assertEqual(out["museValidRefreshWs"], "/ws?view=session&profile=muse&session=thread_ok")
        self.assertTrue(out["museValidRestored"])
        self.assertEqual(out["museHomeRefreshWs"], "/ws?view=home&profile=muse")
        self.assertTrue(out["museHomeStayedHome"])
        self.assertEqual(out["museInvalidRefreshWs"], "/ws?view=session&profile=muse&session=thread_deleted")
        self.assertTrue(out["museInvalidReturnedHome"])
        self.assertEqual(out["museInvalidToast"], "目标会话不存在或已不可用")

    def test_service_worker_notification_click_sets_explicit_session_view(self):
        sw_text = (ROOT / "sw.js").read_text(encoding="utf-8")
        self.assertIn("qs.push('view=session')", sw_text)


if __name__ == "__main__":
    unittest.main()
