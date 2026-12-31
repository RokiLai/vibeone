"""Browser and JSC tests for unified sidebar virtual collaboration folder."""

import json
import os
import pwd
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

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
    return (
        shutil.which("chromium")
        or shutil.which("google-chrome")
        or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    )


def _find_jsc() -> str:
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
    return jsc if os.path.isfile(jsc) else (shutil.which("jsc") or "")


def _load_sidebar_scripts() -> str:
    order = (
        "app-sidebar-collaboration.js",
        "app-sidebar-search.js",
        "app-sidebar-actions.js",
        "app-sidebar.js",
    )
    return "\n".join((ROOT / "static" / name).read_text(encoding="utf-8") for name in order)


def _build_browser_html(setup_js: str, test_js: str) -> str:
    scripts = _load_sidebar_scripts()
    return f"""<!doctype html><meta charset="utf-8">
<style>{(ROOT / 'vendor/tailwind.min.css').read_text(encoding='utf-8')}</style>
<style>{(ROOT / 'static/app.css').read_text(encoding='utf-8')}</style>
<style>.hidden{{display:none}}</style>
<aside id="sidebar">
  <button id="btn-sidebar-refresh" type="button"></button>
  <button id="btn-lang-en" type="button" data-lang-choice="en">EN</button>
  <button id="btn-lang-zh" type="button" data-lang-choice="zh">ZH</button>
  <div id="sidebar-actions-section"><input id="sidebar-search" type="search" value="" /></div>
  <div id="sidebar-sessions"></div>
</aside>
<script>
const $ = id => document.getElementById(id);
const els = {{
  sidebar: $('sidebar'), sidebarSearch: $('sidebar-search'), sidebarSessions: $('sidebar-sessions'),
  settingsModal: null, archivedSearch: null, settingsArchivedList: null,
  settingsArchivedCount: null, busyBadge: null,
}};
const state = {{
  currentProfile: 'agy2', currentSessionId: 'parent_1', currentWorkdir: '/tmp/proj',
  isBusy: false, pendingPermissions: new Map(), sessionsLoaded: false,
  sessionsCache: [], archivedSessionsCache: [], sessionsByProfile: new Map(),
  sidebarSearchQuery: '', sidebarSearchProfile: '', sidebarSearchLoading: false, sidebarSearchHits: new Map(),
  archivedSearchQuery: '', archivedSearchProfile: '', archivedSearchLoading: false, archivedSearchHits: new Map(),
  batchArchiveDir: null, batchSelectedIds: new Set(), batchBusy: false,
  collapsedDirs: new Set(), expandedDirs: new Set(), runningSectionCollapsed: false,
}};
let lang = 'zh';
window.getVibeOneLang = () => lang;
document.addEventListener('click', (e) => {{
  const b = e.target && e.target.closest && e.target.closest('[data-lang-choice]');
  if (b) lang = b.getAttribute('data-lang-choice');
}});
const escapeHtml = s => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const normalizeDirKey = p => String(p || '').replace(/\\/+$/, '') || '/';
const basenamePath = p => String(p || '').split('/').filter(Boolean).pop() || '/';
const parentPathHint = () => '';
const formatRelativeTime = () => '刚刚';
const profileDisplayName = p => ({{ agy2: 'Agy-2', codex: 'Codex-Main', worker1: 'Worker-1' }}[p] || p);
function closeSidebar() {{}}
function showToast() {{}}
function isDesktopSidebarLayout() {{ return true; }}
function isSidebarOpen() {{ return true; }}
const wsSent = [];
function sendWs(msg) {{ wsSent.push(msg); return true; }}
const openedCalls = [];
function openCollaborationChild(group, child) {{ openedCalls.push({{ group, child }}); }}
{setup_js}
window.onerror = msg => {{ document.body.dataset.error = String(msg); }};
</script>
<script>{scripts}</script>
<script>
const wait = ms => new Promise(r => setTimeout(r, ms));
const check = (cond, label) => {{ if (!cond) throw new Error(label); }};
window.addEventListener('load', async () => {{
  try {{
    {test_js}
    document.body.dataset.result = 'pass';
  }} catch (err) {{
    document.body.dataset.error = err && err.message ? err.message : String(err);
  }}
}});
</script>"""


def _run_browser_html(html_doc: str, filename: str) -> str:
    chrome = _find_browser()
    if not chrome or not os.path.exists(chrome):
        raise unittest.SkipTest("Headless Chromium not available")
    with tempfile.TemporaryDirectory() as d:
        html_path = Path(d) / filename
        html_path.write_text(html_doc, encoding="utf-8")
        result = subprocess.run(
            [
                chrome,
                "--headless",
                "--use-mock-keychain",
                "--disable-background-networking",
                "--disable-gpu",
                "--user-data-dir=" + d,
                "--no-first-run",
                "--virtual-time-budget=3000",
                "--window-size=1100,820",
                "--dump-dom",
                html_path.as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=25,
            check=True,
        )
        return result.stdout.split("<body", 1)[-1].split(">", 1)[0]


class CollaborationFolderSidebarTest(unittest.TestCase):
    def test_jsc_unique_child_count_and_project_isolation(self) -> None:
        jsc = _find_jsc()
        if not jsc:
            self.skipTest("JavaScriptCore (jsc) not available")
        collab_js = (ROOT / "static" / "app-sidebar-collaboration.js").read_text(encoding="utf-8")
        sidebar_js = (ROOT / "static" / "app-sidebar.js").read_text(encoding="utf-8")
        harness = f"""
const regularSessionIds = [];
const els = {{ settingsModal: null, sidebarSearch: {{ value: '' }}, sidebarSessions: {{ innerHTML: '', appendChild() {{}} }} }};
const state = {{
  currentSessionId: 'parent_1', currentWorkdir: '/tmp/proj', currentProfile: 'agy2',
  showCollaborationChildren: true, isBusy: false, pendingPermissions: new Map(),
  sessionsLoaded: true,
  sessionsCache: [
    {{ session_id: 'parent_1', cwd: '/tmp/proj', title: 'Lead', updated_at: 30 }},
    {{ session_id: 'child_1', cwd: '/tmp/proj', title: 'Child Flagged', updated_at: 40, is_collaboration_child: true }},
    {{ session_id: 'child_2', cwd: '/tmp/proj', title: 'Child Unflagged', updated_at: 50 }},
  ],
  sidebarSearchQuery: '', sidebarSearchProfile: '', sidebarSearchHits: new Map(), sidebarSearchLoading: false,
  batchArchiveDir: null, batchSelectedIds: new Set(), collapsedDirs: new Set(), expandedDirs: new Set(),
}};
const window = {{ getVibeOneLang: () => 'zh' }};
const document = {{
  createElement() {{
    return {{
      className: '', title: '', innerHTML: '', textContent: '', children: [],
      setAttribute(k, v) {{
        if (k === 'data-sb-action') this._act = v;
        if (k === 'data-sid' && this._act === 'open-session') regularSessionIds.push(v);
      }},
      addEventListener() {{}},
      appendChild(c) {{ this.children.push(c); }},
    }};
  }},
}};
function updateArchivedBadge() {{}}
function normalizeDirKey(p) {{ return p || '/'; }}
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
{collab_js}
{sidebar_js}
if (_collabWorkdirLabel('C:\\\\projects\\\\Demo') !== 'Demo') throw Error('windows project');
recordSidebarCollaborationData({{
  current_profile: 'agy2',
  collaboration_groups: [{{
    parent_id: 'parent_1', parent_profile: 'codex', parent_title: 'Lead Task',
    children: [
      {{ task_id: 't1', session_id: 'child_1', profile: 'agy2', device_id: null, device_name: null, workdir: '/tmp/proj', title: 'Older', status: 'completed', remote: false }},
      {{ task_id: 't2', session_id: 'child_1', profile: 'local/agy2', device_id: null, device_name: null, workdir: '/tmp/proj', title: 'Active Reuse', status: 'running', remote: false }},
      {{ task_id: 't3', session_id: 'child_2', profile: 'agy2', device_id: null, device_name: null, workdir: '/tmp/proj', title: 'Child Unflagged', status: 'submitted', remote: false }},
      {{ task_id: 'rt1', session_id: null, profile: 'codex', device_id: 'dev-1', device_name: 'Mini', workdir: '/srv/a', title: 'Remote 1', status: 'approval', remote: true }},
      {{ task_id: 'rt2', session_id: null, profile: 'codex', device_id: 'dev-1', device_name: 'Mini', workdir: '/srv/a', title: 'Remote 2', status: 'completed', remote: true }},
    ],
  }}],
}});
const view = getSidebarCollabFolderView('', new Map());
renderSidebarSessions();
print(JSON.stringify({{
  folderMode: isSidebarCollabFolderMode(),
  totalUniqueChildren: view.totalUniqueChildren,
  approvalCount: view.approvalCount,
  activeCount: view.activeCount,
  firstChildTitle: view.groups[0].items[0].child.title,
  regularSessionIds,
}}));
"""
        res = subprocess.run([jsc, "-e", harness], capture_output=True, text=True, check=True)
        out = json.loads(res.stdout.strip())
        self.assertTrue(out["folderMode"])
        self.assertEqual(out["totalUniqueChildren"], 4)
        self.assertEqual(out["approvalCount"], 1)
        self.assertEqual(out["activeCount"], 1)
        self.assertEqual(out["firstChildTitle"], "Active Reuse")
        self.assertEqual(out["regularSessionIds"], ["parent_1"])

    def test_browser_unified_collaboration_folder_flow(self) -> None:
        setup_js = """
let mockGroups = [
  {
    parent_id: 'parent_1', parent_profile: 'codex', parent_title: '架构主控任务',
    children: [
      { task_id: 't1', session_id: 'child_local_1', profile: 'agy2', device_id: null, device_name: null, workdir: '/tmp/proj', title: '前端初版', status: 'completed', remote: false },
      { task_id: 't2', session_id: 'child_local_1', profile: 'agy2', device_id: null, device_name: null, workdir: '/tmp/proj', title: '前端迭代', status: 'running', remote: false },
      { task_id: 'rt1', session_id: null, profile: 'worker1', device_id: 'dev-mini', device_name: 'Mac-Mini-Worker', workdir: '/srv/app', title: '远端构建验证', status: 'approval', remote: true },
    ],
  },
  {
    parent_id: 'parent_2', parent_profile: 'agy2', parent_title: '性能排查主控',
    children: [
      { task_id: 't3', session_id: 'child_local_2', profile: 'codex', device_id: null, device_name: null, workdir: '/tmp/proj', title: 'SQL索引分析', status: 'submitted', remote: false },
      { task_id: 'rt2', session_id: null, profile: 'worker1', device_id: 'dev-lab', device_name: 'Lab-Linux', workdir: '/srv/bench', title: '远端压测任务', status: 'completed', remote: true },
    ],
  },
];
function apiFetch(url) {
  if (url.startsWith('/api/sessions/search')) {
    const qs = new URLSearchParams(url.split('?')[1] || '');
    const q = (qs.get('q') || '').toLowerCase();
    const hits = q.includes('普通开发')
      ? [{ session_id: 'normal_1', cwd: '/tmp/proj', title: '普通开发会话', snippet: '普通开发内容', match_type: 'user', match_count: 1, updated_at: 25 }]
      : [];
    return Promise.resolve({
      ok: true, status: 200,
      json: async () => ({ current_profile: 'agy2', results: hits, hidden_collaboration_children: 1, include_children: false }),
    });
  }
  if (url.startsWith('/api/sessions')) {
    return Promise.resolve({
      ok: true, status: 200,
      json: async () => ({
        current_profile: 'agy2',
        sessions: [
          { session_id: 'parent_1', cwd: '/tmp/proj', title: '架构主控任务', updated_at: 50 },
          { session_id: 'parent_2', cwd: '/tmp/proj', title: '性能排查主控', updated_at: 45 },
          { session_id: 'normal_1', cwd: '/tmp/proj', title: '普通开发会话', updated_at: 40 },
          { session_id: 'child_local_1', cwd: '/tmp/proj', title: '前端迭代', updated_at: 60, is_collaboration_child: true },
          { session_id: 'child_local_2', cwd: '/tmp/proj', title: 'SQL索引分析', updated_at: 55 },
        ],
        archived_sessions: [],
        collaboration_child_count: 2,
        archived_collaboration_child_count: 0,
        collaboration_groups: mockGroups,
      }),
    });
  }
  return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
}
"""
        test_js = """
await loadSidebarSessions(true);
await wait(30);

const legacyToggle = document.getElementById('btn-sidebar-collab-children');
check(!legacyToggle || legacyToggle.classList.contains('hidden'), 'standalone toggle hidden');

const regularIds = () => Array.from(document.querySelectorAll('#sidebar-sessions [data-sb-action="open-session"]')).map(b => b.dataset.sid);
check(JSON.stringify(regularIds().sort()) === JSON.stringify(['normal_1', 'parent_1', 'parent_2']), 'children excluded from regular projects');

let folder = document.getElementById('sidebar-collab-folder');
check(Boolean(folder), 'collab folder rendered');
check(folder.getAttribute('data-collab-collapsed') === '1', 'collapsed by default');
let toggle = folder.querySelector('[data-sb-action="toggle-collab-folder"]');
check(toggle && toggle.getAttribute('aria-expanded') === 'false', 'aria-expanded false by default');
check(toggle.textContent.includes('协作会话'), 'zh folder title');
check(folder.querySelector('[data-collab-folder-count]').getAttribute('data-collab-folder-count') === '4', 'unique child count 4');
check(!folder.querySelector('[data-collab-folder-body]'), 'body not rendered while collapsed');

toggle.click();
await wait(20);
folder = document.getElementById('sidebar-collab-folder');
check(folder.getAttribute('data-collab-collapsed') === '0', 'folder expanded');
check(folder.querySelector('[data-sb-action="toggle-collab-folder"]').getAttribute('aria-expanded') === 'true', 'aria-expanded true');
const parentGroups = Array.from(folder.querySelectorAll('[data-collab-parent-group]'));
check(parentGroups.length === 2, 'two parent groups');
function checkBranches(nodes) {
  nodes.forEach((node, index) => {
    const line = getComputedStyle(node, '::before');
    const last = index === nodes.length - 1;
    if (node.hasAttribute('data-collab-parent-group')) {
      const ring = getComputedStyle(node.firstElementChild, '::before');
      const stem = getComputedStyle(node.firstElementChild, '::after');
      check(ring.borderRadius === '50%' && ring.borderWidth === '2px', 'parent node ring');
      check(line.content === 'none' && getComputedStyle(node, '::after').content === 'none', 'independent parent groups');
      check(stem.top === '13px' && stem.borderLeftWidth === '2px' && stem.pointerEvents === 'none', 'stem begins at parent');
      checkBranches(node.querySelectorAll('[data-collab-child-row]'));
    } else {
      const group = node.closest('[data-collab-parent-group]');
      const header = group.firstElementChild;
      const ring = getComputedStyle(header, '::before');
      const rootX = header.getBoundingClientRect().left + parseFloat(ring.left) + parseFloat(ring.width) / 2;
      const dot = node.querySelector('button .rounded-full').getBoundingClientRect();
      const row = node.getBoundingClientRect();
      const left = row.left + node.clientLeft + parseFloat(line.left);
      const x = left + parseFloat(line.width);
      const y = row.top + node.clientTop + parseFloat(line.top) + parseFloat(line.height) - 1;
      check(line.pointerEvents === 'none' && Math.abs(left + 1 - rootX) < 1, 'each fork starts on parent stem');
      check(Math.abs(x - dot.left - dot.width / 2) < 1 && Math.abs(y - dot.top - dot.height / 2) < 1, 'fork reaches status dot center');
      check(line.borderLeftWidth === '2px' && line.borderBottomWidth === '2px' && line.borderBottomLeftRadius === '10px', 'rounded fork for each sibling');
      const tail = getComputedStyle(node, '::after');
      check(last ? tail.content === 'none' : tail.left === line.left && tail.borderLeftWidth === '2px' && tail.bottom === '0px', 'parent stem stops at last fork');
    }
  });
}
checkBranches(parentGroups);
check(parentGroups[0].getAttribute('data-collab-parent-group') === 'parent_1', 'parent 1 group first');
check(parentGroups[0].textContent.includes('架构主控任务') && parentGroups[0].textContent.includes('Codex-Main'), 'parent 1 header');
check(parentGroups[1].getAttribute('data-collab-parent-group') === 'parent_2', 'parent 2 group second');
check(folder.querySelectorAll('[data-sb-action="open-collab-child"]').length === 4, '4 unique child rows rendered');
check(parentGroups[0].textContent.includes('前端迭代') && !parentGroups[0].textContent.includes('前端初版'), 'deduped local child kept active task');
check(parentGroups[0].textContent.includes('远程') && parentGroups[0].textContent.includes('Mac-Mini-Worker'), 'remote badge and device name');

const localBtn = folder.querySelector('[data-sb-action="open-collab-child"][data-sid="child_local_1"]');
check(Boolean(localBtn), 'local child button found');
localBtn.click();
check(openedCalls.length === 1 && openedCalls[0].group === mockGroups[0] && openedCalls[0].child === mockGroups[0].children[1], 'exact local group/child passed');
check(wsSent.length === 0, 'no direct sendWs on collab child click');

const remoteBtn = folder.querySelector('[data-sb-action="open-collab-child"][data-task-id="rt1"]');
check(Boolean(remoteBtn) && !remoteBtn.getAttribute('data-sid'), 'remote child has no sid');
remoteBtn.click();
check(openedCalls.length === 2 && openedCalls[1].group === mockGroups[0] && openedCalls[1].child === mockGroups[0].children[2], 'exact remote group/child passed');

folder.querySelector('[data-sb-action="toggle-collab-folder"]').click();
await wait(20);
check(document.getElementById('sidebar-collab-folder').getAttribute('data-collab-collapsed') === '1', 'collapsed back');

els.sidebarSearch.value = 'Mac-Mini-Worker';
scheduleSidebarSearch();
await wait(260);
check(regularIds().length === 0, 'no regular sessions for remote device search');
folder = document.getElementById('sidebar-collab-folder');
check(Boolean(folder) && folder.getAttribute('data-collab-collapsed') === '0', 'folder auto-expanded on search match');
check(folder.querySelector('[data-collab-folder-count]').getAttribute('data-collab-folder-count') === '1', 'filtered count 1');
checkBranches(folder.querySelectorAll('[data-collab-parent-group]'));
folder.querySelector('[data-sb-action="open-collab-child"][data-task-id="rt1"]').click();
check(openedCalls.length === 3 && openedCalls[2].group === mockGroups[0] && openedCalls[2].child === mockGroups[0].children[2], 'filtered remote click passes original group/child');

els.sidebarSearch.value = '性能排查主控';
scheduleSidebarSearch();
await wait(260);
folder = document.getElementById('sidebar-collab-folder');
check(Boolean(folder) && folder.querySelector('[data-collab-folder-count]').getAttribute('data-collab-folder-count') === '2', 'parent title match shows 2 children');

els.sidebarSearch.value = '普通开发';
scheduleSidebarSearch();
await wait(260);
check(!document.getElementById('sidebar-collab-folder'), 'folder hidden when search only matches regular session');
check(JSON.stringify(regularIds()) === JSON.stringify(['normal_1']), 'regular session shown');

els.sidebarSearch.value = 'completely_unmatched_token';
scheduleSidebarSearch();
await wait(260);
check(!document.getElementById('sidebar-collab-folder'), 'folder hidden on unmatched search');
check(!els.sidebarSessions.textContent.includes('已隐藏'), 'no legacy hidden hint in folder mode');

els.sidebarSearch.value = '';
scheduleSidebarSearch();
await wait(30);
folder = document.getElementById('sidebar-collab-folder');
check(Boolean(folder) && folder.getAttribute('data-collab-collapsed') === '1', 'restored collapsed after clearing search');
check(folder.querySelector('[data-collab-folder-count]').getAttribute('data-collab-folder-count') === '4', 'restored count 4');

folder.querySelector('[data-sb-action="toggle-collab-folder"]').click();
await wait(20);
document.getElementById('btn-lang-en').click();
await wait(30);
folder = document.getElementById('sidebar-collab-folder');
check(folder.textContent.includes('Collaboration Sessions'), 'en folder title');
check(folder.textContent.includes('Remote'), 'en remote pill');
check(folder.textContent.includes('Running') && folder.textContent.includes('Pending') && folder.textContent.includes('Submitted') && folder.textContent.includes('Completed'), 'en status labels');

mockGroups = [];
await loadSidebarSessions(true);
await wait(30);
check(!document.getElementById('sidebar-collab-folder'), 'empty groups hides folder');
const toggleAfterEmpty = document.getElementById('btn-sidebar-collab-children');
check(!toggleAfterEmpty || toggleAfterEmpty.classList.contains('hidden'), 'empty groups keeps legacy toggle hidden');
"""
        body_tag = _run_browser_html(_build_browser_html(setup_js, test_js), "collab_folder.html")
        self.assertNotIn("data-error", body_tag, f"Browser error: {body_tag}")
        self.assertIn('data-result="pass"', body_tag)

    def test_browser_legacy_server_fallback_toggle_with_folder_script_loaded(self) -> None:
        setup_js = """
let serverMode = 'legacy';
const allSessions = [
  { session_id: 'parent_1', cwd: '/tmp/proj', title: '主控会话', updated_at: 30 },
  { session_id: 'child_1', cwd: '/tmp/proj', title: '子会话', updated_at: 40, is_collaboration_child: true },
];
function apiFetch(url) {
  if (url.startsWith('/api/sessions')) {
    const qs = new URLSearchParams(url.split('?')[1] || '');
    const inc = qs.get('include_children') === '1';
    const payload = {
      current_profile: 'agy2',
      sessions: inc ? allSessions : allSessions.filter(s => !s.is_collaboration_child),
      archived_sessions: [],
      collaboration_child_count: 1,
      archived_collaboration_child_count: 0,
      include_children: inc,
    };
    if (serverMode === 'new') {
      payload.collaboration_groups = [{
        parent_id: 'parent_1', parent_profile: 'agy2', parent_title: '主控会话',
        children: [
          { task_id: 't1', session_id: 'child_1', profile: 'agy2', device_id: null, device_name: null, workdir: '/tmp/proj', title: '子会话', status: 'running', remote: false },
        ],
      }];
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => payload });
  }
  return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
}
"""
        test_js = """
await loadSidebarSessions(true);
await wait(30);
const listIds = () => Array.from(document.querySelectorAll('#sidebar-sessions [data-sb-action="open-session"]')).map(b => b.dataset.sid);
check(!document.getElementById('sidebar-collab-folder'), 'legacy mode has no virtual folder');
const toggle = document.getElementById('btn-sidebar-collab-children');
check(toggle && !toggle.classList.contains('hidden') && toggle.textContent.includes('协作子会话 (1)'), 'legacy fallback toggle visible');
check(JSON.stringify(listIds()) === JSON.stringify(['parent_1']), 'legacy hides child initially');

toggle.click();
await wait(40);
check(toggle.getAttribute('aria-pressed') === 'true', 'legacy toggle active');
check(listIds().includes('child_1') && listIds().includes('parent_1'), 'legacy toggle reveals child in project');

serverMode = 'new';
await loadSidebarSessions(true);
await wait(40);
check(toggle.classList.contains('hidden'), 'legacy toggle hidden after receiving collaboration_groups');
check(JSON.stringify(listIds()) === JSON.stringify(['parent_1']), 'child removed from regular project in folder mode');
check(Boolean(document.getElementById('sidebar-collab-folder')), 'virtual folder appears in new server mode');
"""
        body_tag = _run_browser_html(_build_browser_html(setup_js, test_js), "collab_folder_legacy.html")
        self.assertNotIn("data-error", body_tag, f"Browser error: {body_tag}")
        self.assertIn('data-result="pass"', body_tag)


if __name__ == "__main__":
    unittest.main()
