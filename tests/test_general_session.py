import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")

import server
from vibeone import config
from vibeone.engines.acp import AgyACPManager
from vibeone.routes.static_assets import render_index_html
from vibeone.schemas import NewSessionRequest
from vibeone.web_build import load_app_script_files


class GeneralSessionConfigTest(unittest.TestCase):
    def test_ensure_and_match_general_workdir(self):
        with tempfile.TemporaryDirectory(prefix="vibeone-gen-") as tmp:
            target = str(Path(tmp) / "general")
            with patch.dict(os.environ, {"VIBEONE_GENERAL_WORKDIR": target}):
                resolved = config.ensure_general_workdir()
                self.assertTrue(os.path.isdir(resolved))
                with patch.object(config, "VIBEONE_GENERAL_WORKDIR", resolved):
                    self.assertTrue(config.is_general_workdir(resolved))
                    self.assertTrue(config.is_general_workdir(resolved + os.sep))
                    self.assertFalse(config.is_general_workdir(tmp))
                    self.assertFalse(config.is_general_workdir(""))
                    self.assertFalse(config.is_general_workdir(None))


class GeneralSessionRoutesTest(unittest.IsolatedAsyncioTestCase):
    async def test_sessions_api_exposes_general_workdir(self):
        fake_mgr = MagicMock()
        fake_mgr.current_profile = "default"
        fake_mgr.session_id = "sid-1"
        fake_mgr.workdir = config.VIBEONE_GENERAL_WORKDIR
        fake_mgr._runtimes = {}
        fake_mgr.list_sessions = AsyncMock(return_value=[])
        fake_mgr.get_shortcut_dirs.return_value = []

        fake_pool = MagicMock()
        fake_pool.active = fake_mgr
        fake_pool.get_manager.return_value = fake_mgr

        with patch.object(server, "manager", fake_pool):
            res = await server.get_sessions(_token="test-master-token")
            self.assertEqual(res["general_workdir"], config.VIBEONE_GENERAL_WORKDIR)

    async def test_create_new_session_api_with_general_flag(self):
        fake_mgr = MagicMock()
        fake_mgr.session_id = "sid-gen"
        fake_mgr.workdir = config.VIBEONE_GENERAL_WORKDIR
        fake_mgr.reset_session = AsyncMock(return_value="sid-gen")

        fake_pool = MagicMock()
        fake_pool.get_manager.return_value = fake_mgr

        with patch.object(server, "manager", fake_pool):
            res = await server.create_new_session_api(
                body=NewSessionRequest(general=True),
                _token="test-master-token",
            )
            fake_mgr.reset_session.assert_awaited_once_with(workdir=config.VIBEONE_GENERAL_WORKDIR)
            self.assertTrue(res["ok"])
            self.assertEqual(res["session_id"], "sid-gen")
            self.assertEqual(res["workdir"], config.VIBEONE_GENERAL_WORKDIR)
            self.assertTrue(res["is_general_session"])

    def test_snapshot_and_status_include_general_session_flags(self):
        mgr = AgyACPManager(workdir=config.VIBEONE_GENERAL_WORKDIR, store=server.store, profile="default")
        mgr.session_id = "sid-gen"
        rt = mgr._get_or_create_runtime("sid-gen", workdir=config.VIBEONE_GENERAL_WORKDIR, title="测试对话")
        rt.workdir = config.VIBEONE_GENERAL_WORKDIR

        snap = mgr.get_snapshot(sid="sid-gen")
        self.assertEqual(snap["general_workdir"], config.VIBEONE_GENERAL_WORKDIR)
        self.assertTrue(snap["is_general_session"])

        status = mgr._build_status_payload(sid="sid-gen")["data"]
        self.assertEqual(status["general_workdir"], config.VIBEONE_GENERAL_WORKDIR)
        self.assertTrue(status["is_general_session"])

        rt.workdir = str(config.BASE_DIR)
        snap_proj = mgr.get_snapshot(sid="sid-gen")
        self.assertFalse(snap_proj["is_general_session"])


class GeneralSessionFrontendTest(unittest.TestCase):
    def test_manifest_and_html_include_general_session_controls(self):
        scripts = load_app_script_files(config.BASE_DIR)
        self.assertIn("app-general-session.js", scripts)
        self.assertIn("app-i18n-dict-general.js", scripts)

        html = render_index_html()
        self.assertIn('id="btn-sidebar-new-general"', html)
        self.assertIn('id="btn-sidebar-new"', html)
        self.assertIn('id="btn-dir-create-general"', html)
        self.assertIn('id="header-dir-icon"', html)

    def test_jsc_general_session_ui_behavior(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.exists(jsc):
            self.skipTest("jsc not available")
        general_js = (config.BASE_DIR / "static" / "app-general-session.js").read_text(encoding="utf-8")
        dir_menu_js = (config.BASE_DIR / "static" / "app-sidebar-dir-menu.js").read_text(encoding="utf-8")
        sidebar_js = (config.BASE_DIR / "static" / "app-sidebar.js").read_text(encoding="utf-8")
        harness = f"""
const classList = () => {{
  const set = new Set();
  return {{
    add(c) {{ set.add(c); }},
    remove(c) {{ set.delete(c); }},
    contains(c) {{ return set.has(c); }},
    toggle(c, force) {{ if (force === undefined) {{ if (set.has(c)) set.delete(c); else set.add(c); }} else if (force) set.add(c); else set.delete(c); }},
  }};
}};
const pathNode = {{ d: '', setAttribute(k, v) {{ if (k === 'd') this.d = v; }} }};
const headerNewBtn = {{ title: '' }};
const els = {{
  settingsModal: null,
  dirModal: {{ classList: classList() }},
  sidebarSearch: {{ value: '' }},
  sidebarSessions: {{ innerHTML: '', children: [], appendChild(n) {{ this.children.push(n); }} }},
  headerDirLabel: {{ textContent: '', classList: classList() }},
  headerDir: {{ title: '', classList: classList() }},
  headerDirIcon: {{ classList: classList(), querySelector() {{ return pathNode; }} }},
  btnDiff: {{ classList: classList() }},
}};
const $ = (id) => (id === 'btn-header-new' ? headerNewBtn : null);
const state = {{
  currentSessionId: 's-proj',
  currentWorkdir: '/tmp/proj',
  generalWorkdir: '/Users/roki/.vibeone/general',
  currentProfile: 'default',
  isBusy: false,
  pendingPermissions: new Map(),
  sessionsCache: [
    {{ session_id: 's-proj', cwd: '/tmp/proj', title: 'Proj', updated_at: 200 }},
    {{ session_id: 's-gen', cwd: '/Users/roki/.vibeone/general', title: 'Chat', updated_at: 100 }},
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
const makeNode = (tag) => ({{
  tag, className: '', title: '', innerHTML: '', textContent: '', attrs: {{}}, children: [],
  setAttribute(k, v) {{ this.attrs[k] = v; }},
  getAttribute(k) {{ return this.attrs[k] || ''; }},
  addEventListener() {{}},
  appendChild(c) {{ this.children.push(c); }},
}});
const document = {{ createElement: makeNode }};
function updateArchivedBadge() {{}}
function normalizeDirKey(p) {{ return String(p || '').replace(/\\/+$/, '') || '/'; }}
function basenamePath(p) {{ return String(p || '').split('/').filter(Boolean).pop() || p; }}
function parentPathHint() {{ return ''; }}
function escapeHtml(s) {{ return String(s || ''); }}
function formatRelativeTime() {{ return ''; }}
function closeSidebar() {{}}
function closeDirModal() {{}}
function showToast() {{}}
function renderSidebarRunningSection() {{}}
const sentWs = [];
function sendWs(payload) {{ sentWs.push(payload); return true; }}
function syncCurrentSession() {{}}
function exitBatchArchiveMode() {{}}

{general_js}
{dir_menu_js}
{sidebar_js}

applyHeaderWorkdirState('/Users/roki/.vibeone/general', true);
const genDiffHidden = els.btnDiff.classList.contains('hidden');
const genLabel = els.headerDirLabel.textContent;
applyHeaderWorkdirState('/tmp/proj', false);
const projDiffHidden = els.btnDiff.classList.contains('hidden');
const projLabel = els.headerDirLabel.textContent;

requestNewGeneralSession();
renderSidebarSessions({{ force: true }});

const collectActions = (node) => {{
  const out = [];
  const act = node.getAttribute('data-sb-action');
  if (act) out.push(act);
  (node.children || []).forEach((c) => out.push(...collectActions(c)));
  return out;
}};
const groupOrder = els.sidebarSessions.children.map((sec) => {{
  const header = sec.children[0];
  const toggleBtn = header.children[0];
  const actions = header.children[1];
  const actionTypes = collectActions(actions);
  return {{ cwd: toggleBtn.getAttribute('data-cwd'), title: toggleBtn.title, actionTypes }};
}});
print(JSON.stringify({{ genDiffHidden, genLabel, projDiffHidden, projLabel, sentWs, groupOrder }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertTrue(out["genDiffHidden"])
        self.assertEqual(out["genLabel"], "通用对话")
        self.assertFalse(out["projDiffHidden"])
        self.assertEqual(out["projLabel"], "proj")
        self.assertEqual(out["sentWs"], [{"type": "new_session", "general": True}])
        # General group pinned first despite older updated_at, and has no remove-dir button
        self.assertEqual(out["groupOrder"][0]["cwd"], "/Users/roki/.vibeone/general")
        self.assertNotIn("remove-dir", out["groupOrder"][0]["actionTypes"])
        self.assertIn("new-in-dir", out["groupOrder"][0]["actionTypes"])
        self.assertEqual(out["groupOrder"][1]["cwd"], "/tmp/proj")
        self.assertIn("remove-dir", out["groupOrder"][1]["actionTypes"])


if __name__ == "__main__":
    unittest.main()
