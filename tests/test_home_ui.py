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
        ):
            self.assertIn(marker, html)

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
        home_js = (ROOT / "static" / "app-home.js").read_text(encoding="utf-8")
        harness = f"""
const window = globalThis;
class URLSearchParams {{
  constructor(init = '') {{
    this._p = [];
    String(init || '').replace(/^\\?/, '').split('&').filter(Boolean).forEach((pair) => {{
      const [k, v = ''] = pair.split('=');
      this._p.push([decodeURIComponent(k), decodeURIComponent(v)]);
    }});
  }}
  get(k) {{ const f = this._p.find(([x]) => x === k); return f ? f[1] : null; }}
  set(k, v) {{ const i = this._p.findIndex(([x]) => x === k); if (i >= 0) this._p[i][1] = String(v); else this._p.push([String(k), String(v)]); }}
  toString() {{ return this._p.map(([k, v]) => `${{encodeURIComponent(k)}}=${{encodeURIComponent(v)}}`).join('&'); }}
}}
{dict_js}
const store = new Map();
window.sessionStorage = {{
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
}};
const location = {{ search: '' }};
const calls = [];
const handlers = {{}};
function makeEl(id) {{
  const cls = new Set();
  const attrs = {{}};
  return {{
    id,
    dataset: {{}},
    classList: {{
      add(c) {{ cls.add(c); }},
      remove(c) {{ cls.delete(c); }},
      toggle(c, v) {{ if (v) cls.add(c); else cls.delete(c); }},
      contains(c) {{ return cls.has(c); }},
    }},
    setAttribute(k, v) {{ attrs[k] = String(v); }},
    removeAttribute(k) {{ delete attrs[k]; }},
    getAttribute(k) {{ return attrs[k] ?? null; }},
    addEventListener(ev, fn) {{ handlers[`${{id}}:${{ev}}`] = fn; }},
  }};
}}
const dom = {{
  app: makeEl('app'),
  'home-view': makeEl('home-view'),
  'btn-home-new-general': makeEl('btn-home-new-general'),
  'btn-home-pick-dir': makeEl('btn-home-pick-dir'),
  'btn-home-open-sidebar': makeEl('btn-home-open-sidebar'),
  'btn-sidebar-home': makeEl('btn-sidebar-home'),
  'btn-brand-reload': makeEl('btn-brand-reload'),
}};
const document = {{ getElementById: (id) => dom[id] || null }};
const $ = (id) => dom[id] || null;
const els = {{
  homeView: dom['home-view'],
  btnSidebarHome: dom['btn-sidebar-home'],
  btnHomeNewGeneral: dom['btn-home-new-general'],
  btnHomePickDir: dom['btn-home-pick-dir'],
  btnHomeOpenSidebar: dom['btn-home-open-sidebar'],
}};
const state = {{
  viewMode: 'home',
  currentProfile: 'agy2',
  currentSessionId: '',
  currentWorkdir: '',
  switchingToSessionId: '',
  switchingToProfile: '',
  switchingToView: '',
  pendingSessionOpen: false,
  lastSessionByProfile: new Map(),
  pendingPermissions: new Map(),
}};
function requestNewGeneralSession() {{ calls.push('new-general'); }}
function openDirModal(p) {{ calls.push(`pick-dir:${{p}}`); }}
function openSidebar() {{ calls.push('open-sidebar'); }}
function closeSidebar() {{ calls.push('close-sidebar'); }}
function sendWs(m) {{ calls.push(`ws:${{m.type}}`); return true; }}
function renderSidebarSessions() {{}}
{home_view_js}
{home_js}
const initialIsHome = dom.app.classList.contains('is-home-view') && !dom['home-view'].classList.contains('hidden');
handlers['btn-home-new-general:click']();
handlers['btn-home-pick-dir:click']();
handlers['btn-home-open-sidebar:click']();
state.viewMode = 'session';
state.currentSessionId = 's1';
handlers['btn-sidebar-home:click']();
state.viewMode = 'session';
state.currentSessionId = 's2';
handlers['btn-brand-reload:click']();
print(JSON.stringify({{
  initialIsHome,
  calls,
  i18n: {{
    home: window.__VIBEONE_ZH_TO_EN['首页'],
    backHome: window.__VIBEONE_ZH_TO_EN['返回首页'],
    pickDir: window.__VIBEONE_ZH_TO_EN['选择项目目录'],
    viewSessions: window.__VIBEONE_ZH_TO_EN['查看已有会话'],
    subtitle: window.__VIBEONE_ZH_TO_EN['选择项目目录或直接开始通用对话'],
    invalid: window.__VIBEONE_ZH_TO_EN['目标会话不存在或已不可用'],
    removed: window.__VIBEONE_ZH_TO_EN['当前会话已被移除'],
    archiveHint: window.__VIBEONE_ZH_TO_EN['（包含当前会话，将返回首页）'],
  }},
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertTrue(out["initialIsHome"])
        self.assertEqual(
            out["calls"],
            [
                "new-general",
                "pick-dir:",
                "open-sidebar",
                "close-sidebar",
                "ws:go_home",
                "close-sidebar",
                "ws:go_home",
            ],
        )
        self.assertEqual(out["i18n"]["home"], "Home")
        self.assertEqual(out["i18n"]["backHome"], "Back to Home")
        self.assertEqual(out["i18n"]["pickDir"], "Choose Project Folder")
        self.assertEqual(out["i18n"]["viewSessions"], "View Existing Sessions")
        self.assertEqual(out["i18n"]["subtitle"], "Choose a project folder or start a general chat")
        self.assertEqual(out["i18n"]["invalid"], "Target session does not exist or is unavailable")
        self.assertEqual(out["i18n"]["removed"], "Current session was removed")
        self.assertEqual(out["i18n"]["archiveHint"], " (Includes active session; will return to Home)")

    def test_service_worker_notification_click_sets_explicit_session_view(self):
        sw_text = (ROOT / "sw.js").read_text(encoding="utf-8")
        self.assertIn("qs.push('view=session')", sw_text)


if __name__ == "__main__":
    unittest.main()
