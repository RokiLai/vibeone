"""Tests for hiding collaboration child sessions in sidebar & search with optional show toggle."""

import json
import os
import pwd
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

import server  # noqa: E402
from vibeone import AgyACPManager, CodexAppServerManager, SessionStore  # noqa: E402
from vibeone.collaboration.control import Control, Selection  # noqa: E402
from vibeone.collaboration.store import TaskStore  # noqa: E402
from vibeone.schemas import SwitchSessionRequest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _find_browser() -> str:
    roots = [Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])] if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") else []
    roots.append(Path.home() / "Library/Caches/ms-playwright")
    try:
        roots.append(Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library/Caches/ms-playwright")
    except Exception:
        pass
    for root in roots:
        cached = sorted(root.glob("chromium_headless_shell-*/*/chrome-headless-shell"))
        if cached:
            return str(cached[-1])
    return shutil.which("chromium") or shutil.which("google-chrome") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    return jsc if os.path.isfile(jsc) else (shutil.which("jsc") or "")


class CollaborationSidebarApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj = self.root / "proj"
        self.proj.mkdir()
        self.db_path = self.root / "collab_sidebar.db"
        self.store = SessionStore(self.db_path)

        # Seed parent, normal, active child, archived child, and archived normal sessions
        rows = [
            ("parent_1", "主控重构任务", 600.0, "codex", "p_i1", "user", "协作总控 shared_keyword"),
            ("normal_1", "普通开发会话", 500.0, "agy2", "n_i1", "user", "普通任务 shared_keyword"),
            ("normal_2", "普通排查会话", 490.0, "agy2", "n_i2", "assistant", "普通第二条 shared_keyword"),
            ("child_active", "委派子会话A", 550.0, "agy2", "c_i1", "assistant", "子会话成果 shared_keyword child_only_token"),
            ("child_archived", "已归档子会话B", 450.0, "agy2", "c_i2", "assistant", "归档子会话 archived_child_token"),
            ("normal_archived", "普通归档会话", 440.0, "agy2", "n_arc", "assistant", "普通归档 archived_child_token"),
        ]
        for sid, title, ts, prof, iid, kind, text in rows:
            self.store.upsert_session(sid, str(self.proj), title, updated_at=ts, touch=True, profile=prof)
            self.store.upsert_item(sid, {"id": iid, "type": kind, "text": text, "ts": ts + 1.0})

        self.mgr_agy2 = AgyACPManager(str(self.proj), self.store, profile="agy2")
        self.mgr_agy2.session_id = "normal_1"
        self.mgr_agy2._add_archived_sessions({"child_archived", "normal_archived"})
        self.mgr_agy2.start = AsyncMock(return_value=None)
        self.mgr_agy2._fetch_cached_acp_sessions = AsyncMock(return_value=[])

        self.mgr_codex = CodexAppServerManager(str(self.proj), self.store, profile="codex")
        self.mgr_codex.session_id = "parent_1"
        self.mgr_codex.start = AsyncMock(return_value=None)
        self.mgr_codex._fetch_cached_threads = AsyncMock(return_value=[])
        self.mgr_codex._schedule_thread_list_bg_refresh = lambda **kw: None

        self._orig_managers = dict(server.manager._managers)
        self._orig_current = server.manager.current_profile
        self._orig_store = server.manager.store
        server.manager._managers.clear()
        server.manager._managers["agy2"] = self.mgr_agy2
        server.manager._managers["codex"] = self.mgr_codex
        server.manager.current_profile = "agy2"
        server.manager.store = self.store

    async def asyncTearDown(self) -> None:
        server.manager._managers.clear()
        server.manager._managers.update(self._orig_managers)
        server.manager.current_profile = self._orig_current
        server.manager.store = self._orig_store
        self.store._conn.close()
        self._tmp.cleanup()

    def _seed_collaboration_tasks(self) -> None:
        ts = TaskStore(self.db_path, "parent_1", recover=False)
        try:
            t1 = ts.create("k1", json.dumps({"title": "子任务A"}), "local/agy2")
            ts.update(t1, "running", child="child_active")
            t2 = ts.create("k2", json.dumps({"title": "子任务B"}), "local/agy2")
            ts.update(t2, "completed", child="child_archived")
            # Queued task with NULL child must not break filtering
            ts.create("k3", json.dumps({"title": "排队任务"}), "local/agy2")
        finally:
            ts.db.close()

    async def test_missing_collaboration_tasks_table_is_handled_gracefully(self) -> None:
        # Before TaskStore ever runs, collaboration_tasks table does not exist
        res = await server.get_sessions(profile="agy2", _token="test-master-token")
        ids = {s["session_id"] for s in res["sessions"]}
        self.assertEqual(ids, {"normal_1", "normal_2", "child_active"})
        self.assertEqual(res["collaboration_child_count"], 0)
        self.assertEqual(res["archived_collaboration_child_count"], 0)

        search = await server.search_sessions_api(
            q="shared_keyword", profile="agy2", scope="active", limit=50, _token="test-master-token"
        )
        self.assertEqual({r["session_id"] for r in search["results"]}, {"normal_1", "normal_2", "child_active"})
        self.assertEqual(search["hidden_collaboration_children"], 0)

    async def test_sessions_list_hides_children_by_default_and_shows_when_toggled(self) -> None:
        self._seed_collaboration_tasks()

        # Default (include_children=False): hides active & archived child sessions
        hidden = await server.get_sessions(profile="agy2", _token="test-master-token")
        self.assertEqual({s["session_id"] for s in hidden["sessions"]}, {"normal_1", "normal_2"})
        self.assertEqual({s["session_id"] for s in hidden["archived_sessions"]}, {"normal_archived"})
        self.assertEqual(hidden["collaboration_child_count"], 1)
        self.assertEqual(hidden["archived_collaboration_child_count"], 1)
        self.assertFalse(hidden["include_children"])

        # Parent session on codex is NOT hidden
        codex_res = await server.get_sessions(profile="codex", _token="test-master-token")
        self.assertEqual([s["session_id"] for s in codex_res["sessions"]], ["parent_1"])
        self.assertEqual(codex_res["collaboration_child_count"], 0)

        # Opt-in show toggle (include_children=True): reveals children with flag
        shown = await server.get_sessions(profile="agy2", include_children=True, _token="test-master-token")
        by_id = {s["session_id"]: s for s in shown["sessions"]}
        self.assertEqual(set(by_id), {"normal_1", "normal_2", "child_active"})
        self.assertTrue(by_id["child_active"].get("is_collaboration_child"))
        self.assertFalse(by_id["normal_1"].get("is_collaboration_child", False))

        arc_by_id = {s["session_id"]: s for s in shown["archived_sessions"]}
        self.assertEqual(set(arc_by_id), {"normal_archived", "child_archived"})
        self.assertTrue(arc_by_id["child_archived"].get("is_collaboration_child"))
        self.assertEqual(shown["collaboration_child_count"], 1)
        self.assertEqual(shown["archived_collaboration_child_count"], 1)
        self.assertTrue(shown["include_children"])

    async def test_sessions_search_hides_children_by_default_and_respects_toggle_and_limit(self) -> None:
        self._seed_collaboration_tasks()

        # Default active search excludes child_active and still fills limit=2 with non-child sessions
        default_hits = await server.search_sessions_api(
            q="shared_keyword", profile="agy2", scope="active", limit=2, _token="test-master-token"
        )
        self.assertEqual({r["session_id"] for r in default_hits["results"]}, {"normal_1", "normal_2"})
        self.assertEqual(default_hits["hidden_collaboration_children"], 1)
        self.assertFalse(default_hits["include_children"])

        # Child-only match returns empty results + hidden count by default
        child_only = await server.search_sessions_api(
            q="child_only_token", profile="agy2", scope="active", limit=50, _token="test-master-token"
        )
        self.assertEqual(child_only["results"], [])
        self.assertEqual(child_only["hidden_collaboration_children"], 1)

        # With include_children=True, child-only match appears with flag
        child_shown = await server.search_sessions_api(
            q="child_only_token",
            profile="agy2",
            scope="active",
            limit=50,
            include_children=True,
            _token="test-master-token",
        )
        self.assertEqual([r["session_id"] for r in child_shown["results"]], ["child_active"])
        self.assertTrue(child_shown["results"][0].get("is_collaboration_child"))
        self.assertEqual(child_shown["hidden_collaboration_children"], 0)
        self.assertTrue(child_shown["include_children"])

        # Archived scope also hides archived child by default and shows with include_children=True
        arc_hidden = await server.search_sessions_api(
            q="archived_child_token", profile="agy2", scope="archived", limit=50, _token="test-master-token"
        )
        self.assertEqual([r["session_id"] for r in arc_hidden["results"]], ["normal_archived"])
        self.assertEqual(arc_hidden["hidden_collaboration_children"], 1)

        arc_shown = await server.search_sessions_api(
            q="archived_child_token",
            profile="agy2",
            scope="archived",
            limit=50,
            include_children=True,
            _token="test-master-token",
        )
        self.assertEqual({r["session_id"] for r in arc_shown["results"]}, {"normal_archived", "child_archived"})

    async def test_direct_data_access_switch_and_return_to_parent_preserved(self) -> None:
        self._seed_collaboration_tasks()

        # Direct items pagination & item detail access for hidden child session remain intact
        page = await server.get_session_items_page("child_active", profile="agy2", _token="test-master-token")
        self.assertEqual([it["id"] for it in page["items"]], ["c_i1"])

        detail = await server.get_session_item_detail(
            "child_active", "c_i1", profile="agy2", _token="test-master-token"
        )
        self.assertEqual(detail["item"]["id"], "c_i1")
        self.assertIn("child_only_token", detail["item"]["text"])

        # Direct session switch to hidden child session remains intact
        self.mgr_agy2.switch_session = AsyncMock(return_value="child_active")
        switched = await server.switch_session_api(
            SwitchSessionRequest(session_id="child_active", profile="agy2"),
            _token="test-master-token",
        )
        self.assertTrue(switched["ok"])
        self.assertEqual(switched["session_id"], "child_active")

        # Collaboration Control.view() still exposes child=True + parent metadata for return-to-parent
        ctrl = Control(server.manager)
        view = ctrl.view(Selection(profile="agy2", session_id="child_active"), compact=True)
        self.assertTrue(view["child"])
        self.assertEqual(view["parent"]["session_id"], "parent_1")
        self.assertEqual(view["parent"]["profile"], "codex")


class CollaborationSidebarFrontendTest(unittest.TestCase):
    def test_jsc_sidebar_hides_collaboration_children_by_default(self) -> None:
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        sidebar_js = (ROOT / "static" / "app-sidebar.js").read_text(encoding="utf-8")
        harness = f"""
const renderedIds = [];
const els = {{
  settingsModal: null,
  sidebarSearch: {{ value: '' }},
  sidebarSessions: {{ innerHTML: '', appendChild() {{}} }},
}};
const state = {{
  currentSessionId: 'normal_1',
  currentWorkdir: '/tmp/proj',
  currentProfile: 'agy2',
  isBusy: false,
  pendingPermissions: new Map(),
  sessionsLoaded: true,
  sessionsCache: [
    {{ session_id: 'normal_1', cwd: '/tmp/proj', title: 'Normal', updated_at: 20 }},
    {{ session_id: 'child_1', cwd: '/tmp/proj', title: 'Child', updated_at: 30, is_collaboration_child: true }},
  ],
  sidebarSearchQuery: '',
  sidebarSearchProfile: '',
  sidebarSearchHits: new Map(),
  sidebarSearchLoading: false,
  batchArchiveDir: null,
  batchSelectedIds: new Set(),
  collapsedDirs: new Set(),
  expandedDirs: new Set(),
}};
const document = {{
  createElement() {{
    return {{
      className: '', title: '', innerHTML: '', textContent: '', children: [],
      setAttribute(k, v) {{ if (k === 'data-sid' && this._act === 'open-session') renderedIds.push(v); if (k === 'data-sb-action') this._act = v; }},
      addEventListener() {{}},
      appendChild(c) {{ this.children.push(c); }},
    }};
  }},
}};
function updateArchivedBadge() {{}}
function normalizeDirKey(p) {{ return p || '/'; }}
function basenamePath(p) {{ return 'proj'; }}
function parentPathHint() {{ return ''; }}
function escapeHtml(s) {{ return String(s || ''); }}
function formatRelativeTime() {{ return ''; }}
function closeSidebar() {{}}
function showToast() {{}}
function sendWs() {{ return true; }}
function syncCurrentSession() {{}}
function exitBatchArchiveMode() {{}}
function renderSidebarRunningSection() {{}}
{sidebar_js}
renderSidebarSessions();
const defaultIds = renderedIds.slice();
renderedIds.length = 0;
state.showCollaborationChildren = true;
renderSidebarSessions({{ force: true }});
const shownIds = renderedIds.slice();
print(JSON.stringify({{ defaultIds, shownIds }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["defaultIds"], ["normal_1"])
        self.assertEqual(set(out["shownIds"]), {"normal_1", "child_1"})

    def test_browser_toggle_search_and_return_to_parent_flow(self) -> None:
        chrome = _find_browser()
        if not chrome or not os.path.exists(chrome):
            self.skipTest("Headless Chromium not available")
        scripts = "\n".join(
            (ROOT / "static" / name).read_text(encoding="utf-8")
            for name in (
                "app-sidebar-search.js", "app-sidebar-actions.js", "app-sidebar.js",
                "app-collaboration-groups.js", "app-collaboration-ui.js",
                "app-collaboration-links.js", "app-collaboration.js",
            )
        )
        collab_tpl = (ROOT / "templates/modals-collaboration.html").read_text(encoding="utf-8")
        html_doc = f"""<!doctype html><meta charset="utf-8">
<style>.hidden{{display:none}}</style>
<header><span id="header-dir"></span></header>
<aside id="sidebar"><button id="btn-sidebar-refresh" type="button"></button>
<div id="sidebar-actions-section"><input id="sidebar-search" type="search" value="" /></div>
<div id="sidebar-sessions"></div></aside><main id="chat-list"></main>{collab_tpl}
<script>
const $ = id => document.getElementById(id);
const els = {{
  sidebar: $('sidebar'), sidebarSearch: $('sidebar-search'), sidebarSessions: $('sidebar-sessions'),
  chatList: $('chat-list'), settingsModal: null, archivedSearch: null,
  settingsArchivedList: null, settingsArchivedCount: null, busyBadge: null,
}};
const state = {{
  currentProfile: 'agy2', currentSessionId: 'parent_1', currentWorkdir: '/tmp/proj',
  isBusy: false, pendingPermissions: new Map(), sessionsLoaded: false,
  sessionsCache: [], archivedSessionsCache: [], sessionsByProfile: new Map(),
  sidebarSearchQuery: '', sidebarSearchProfile: '', sidebarSearchLoading: false, sidebarSearchHits: new Map(),
  archivedSearchQuery: '', archivedSearchProfile: '', archivedSearchLoading: false, archivedSearchHits: new Map(),
  batchArchiveDir: null, batchSelectedIds: new Set(), batchBusy: false,
  collapsedDirs: new Set(), expandedDirs: new Set(), runningSectionCollapsed: false, itemsById: new Map(),
}};
let lang = 'zh';
window.getVibeOneLang = () => lang;
const escapeHtml = s => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('"', '&quot;');
const normalizeDirKey = p => String(p || '').replace(/\\/+$/, '') || '/';
const basenamePath = p => String(p || '').split('/').filter(Boolean).pop() || '/';
const parentPathHint = () => '';
const formatRelativeTime = () => '刚刚';
const profileDisplayName = s => s;
function closeSidebar() {{}}
function showToast() {{}}
function isDesktopSidebarLayout() {{ return true; }}
function isSidebarOpen() {{ return true; }}
const wsSent = [];
function sendWs(msg) {{ wsSent.push(msg); return true; }}
let navTarget = null;
function navigateToProfileSession(p, sid) {{ navTarget = `${{p}}/${{sid}}`; }}
const requestedUrls = [];
const allSessions = [
  {{ session_id: 'parent_1', cwd: '/tmp/proj', title: '主控会话', updated_at: 30 }},
  {{ session_id: 'child_1', cwd: '/tmp/proj', title: '子会话实现', updated_at: 40, is_collaboration_child: true }},
];
let collabPayload = {{
  owner: true, mode: 'auto', choices: [], agents: ['agy2'],
  tasks: [{{ task_id: 't1', parent: 'parent_1', agent: 'local/agy2', session_id: 'child_1', title: '子会话实现', status: 'running', created: 10, updated: 20 }}],
  links: [{{ task_id: 't1', parent: 'parent_1', agent: 'local/agy2', session_id: 'child_1', title: '子会话实现', status: 'running', created: 10, updated: 20 }}],
}};
function apiFetch(url) {{
  requestedUrls.push(url);
  if (url.startsWith('/api/collaboration')) {{
    return Promise.resolve({{ ok: true, status: 200, json: async () => collabPayload }});
  }}
  if (url.startsWith('/api/sessions/search')) {{
    const qs = new URLSearchParams(url.split('?')[1] || '');
    const inc = qs.get('include_children') === '1';
    const hits = inc
      ? [{{ session_id: 'child_1', cwd: '/tmp/proj', title: '子会话实现', snippet: '命中 child_secret', match_type: 'assistant', match_count: 1, updated_at: 40, is_collaboration_child: true }}]
      : [];
    return Promise.resolve({{
      ok: true, status: 200,
      json: async () => ({{ current_profile: 'agy2', results: hits, hidden_collaboration_children: inc ? 0 : 1, include_children: inc }}),
    }});
  }}
  if (url.startsWith('/api/sessions')) {{
    const qs = new URLSearchParams(url.split('?')[1] || '');
    const inc = qs.get('include_children') === '1';
    const visible = inc ? allSessions : allSessions.filter(s => !s.is_collaboration_child);
    return Promise.resolve({{
      ok: true, status: 200,
      json: async () => ({{
        current_profile: 'agy2',
        sessions: visible,
        archived_sessions: [],
        collaboration_child_count: 1,
        archived_collaboration_child_count: 0,
        include_children: inc,
      }}),
    }});
  }}
  return Promise.resolve({{ ok: true, status: 200, json: async () => ({{}}) }});
}}
window.onerror = msg => {{ document.body.dataset.error = String(msg); }};
</script>
<script>{scripts}</script>
<script>
const wait = ms => new Promise(r => setTimeout(r, ms));
const check = (cond, label) => {{ if (!cond) throw new Error(label); }};
window.addEventListener('load', async () => {{
  try {{
    await loadSidebarSessions(true);
    await wait(30);
    const listIds = () => Array.from(document.querySelectorAll('#sidebar-sessions [data-sb-action="open-session"]')).map(b => b.dataset.sid);
    check(JSON.stringify(listIds()) === JSON.stringify(['parent_1']), 'default hides child');
    const toggle = document.getElementById('btn-sidebar-collab-children');
    check(toggle && !toggle.classList.contains('hidden') && toggle.getAttribute('aria-pressed') === 'false', 'toggle visible & off');
    check(toggle.textContent.includes('协作子会话 (1)'), 'toggle shows count');

    // Search while hidden excludes child and shows hidden hint
    els.sidebarSearch.value = 'child_secret';
    scheduleSidebarSearch();
    await wait(260);
    check(listIds().length === 0, 'search hides child by default');
    check(els.sidebarSessions.textContent.includes('已隐藏 1 个协作子会话'), 'search empty hint');

    // Click toggle ON -> reloads sessions + search with include_children=1
    toggle.click();
    await wait(260);
    check(toggle.getAttribute('aria-pressed') === 'true', 'toggle turned on');
    check(JSON.stringify(listIds()) === JSON.stringify(['child_1']), 'search reveals child when toggled');
    check(Boolean(document.querySelector('[data-collab-child="1"]')), 'child row marked');

    // Clear search -> both parent and child visible; clicking child switches to it
    els.sidebarSearch.value = '';
    scheduleSidebarSearch();
    await wait(30);
    check(listIds().includes('parent_1') && listIds().includes('child_1'), 'list shows both when toggled');
    document.querySelector('[data-sb-action="open-session"][data-sid="child_1"]').click();
    check(wsSent.some(m => m.type === 'switch_session' && m.session_id === 'child_1'), 'child session clickable');

    // Click toggle OFF -> immediately hides child again
    toggle.click();
    check(JSON.stringify(listIds()) === JSON.stringify(['parent_1']), 'toggle off hides immediately');

    // English label check
    lang = 'en';
    syncSidebarCollabToggle();
    check(toggle.textContent.includes('Collab sub-sessions (1)'), 'english toggle label');

    // Child view return-to-parent bar still works even while child is hidden from sidebar
    state.currentSessionId = 'child_1';
    collabPayload = {{
      child: true,
      parent: {{ profile: 'codex', session_id: 'parent_1', title: '主控会话' }},
      tasks: [],
      links: collabPayload.links,
    }};
    collabLinks.render(collabPayload);
    const backBtn = document.querySelector('#collab-links .cl-parent');
    check(Boolean(backBtn), 'return-to-parent button rendered');
    backBtn.click();
    check(navTarget === 'codex/parent_1', 'return-to-parent navigation preserved');

    document.body.dataset.result = 'pass';
  }} catch (err) {{
    document.body.dataset.error = err && err.message ? err.message : String(err);
  }}
}});
</script>"""
        with tempfile.TemporaryDirectory() as d:
            html_path = Path(d) / "collab_sidebar.html"
            html_path.write_text(html_doc, encoding="utf-8")
            result = subprocess.run(
                [chrome, "--headless", "--use-mock-keychain", "--disable-background-networking", "--disable-gpu",
                 "--user-data-dir=" + d, "--no-first-run", "--virtual-time-budget=2000",
                 "--window-size=1100,820", "--dump-dom", html_path.as_uri()],
                capture_output=True, text=True, timeout=20, check=True,
            )
            body_tag = result.stdout.split("<body", 1)[-1].split(">", 1)[0]
            self.assertNotIn("data-error", body_tag, f"Browser error: {body_tag}")
            self.assertIn('data-result="pass"', body_tag)


if __name__ == "__main__":
    unittest.main()
