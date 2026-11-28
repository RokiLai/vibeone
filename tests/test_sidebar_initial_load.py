import json
import os
import shutil
import subprocess
import unittest

os.environ.setdefault("VIBEONE_WEB_TOKEN", "test-master-token")
import server


class SidebarInitialLoadTest(unittest.TestCase):
    def _find_jsc(self) -> str:
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
        if not os.path.isfile(jsc):
            jsc = shutil.which("jsc") or ""
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        return jsc

    def test_initial_render_before_sessions_loaded_shows_loading_not_single_dir(self):
        jsc = self._find_jsc()
        sidebar_js = (server.config.BASE_DIR / "static" / "app-sidebar.js").read_text(encoding="utf-8")
        harness = f"""
const appended = [];
const els = {{
  settingsModal: null,
  sidebarSearch: {{ value: '' }},
  sidebarSessions: {{
    innerHTML: '',
    appendChild(el) {{ appended.push(el); }},
  }},
}};
const state = {{
  currentSessionId: 's1',
  currentWorkdir: '/tmp/proj-a',
  currentProfile: 'agy2',
  isBusy: false,
  pendingPermissions: new Map(),
  sessionsCache: [],
  sessionsLoaded: false,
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
  createElement(tag) {{
    return {{
      tag,
      className: '',
      title: '',
      innerHTML: '',
      textContent: '',
      children: [],
      addEventListener() {{}},
      appendChild(c) {{ this.children.push(c); }},
    }};
  }},
}};
function updateArchivedBadge() {{}}
function normalizeDirKey(p) {{ return String(p || '').replace(/\\/+$/, '') || '/'; }}
function basenamePath(p) {{ return String(p || '').split('/').filter(Boolean).pop() || '/'; }}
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

// 1. Before /api/sessions completes, applyStatus triggers renderSidebarSessions()
renderSidebarSessions();
const beforeLoadHtml = els.sidebarSessions.innerHTML;
const beforeLoadAppended = appended.length;

// 2. After /api/sessions completes with multiple directories
state.sessionsLoaded = true;
state.sessionsCache = [
  {{ session_id: 's1', cwd: '/tmp/proj-a', title: 'A1', updated_at: 20 }},
  {{ session_id: 's2', cwd: '/tmp/proj-b', title: 'B1', updated_at: 10 }},
];
renderSidebarSessions();
const afterLoadAppended = appended.length;

print(JSON.stringify({{ beforeLoadHtml, beforeLoadAppended, afterLoadAppended }}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertIn("正在加载工作区与会话", out["beforeLoadHtml"])
        self.assertEqual(out["beforeLoadAppended"], 0)
        self.assertEqual(out["afterLoadAppended"], 2)


if __name__ == "__main__":
    unittest.main()
