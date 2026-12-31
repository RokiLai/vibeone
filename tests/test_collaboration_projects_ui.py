"""Headless browser UI tests for member project authorization (local & remote)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser

SCRIPTS = (
    "app-i18n-dict-collaboration.js",
    "app-i18n.js",
    "app-collaboration-groups.js",
    "app-collaboration-ui.js",
    "app-collaboration-links.js",
    "app-collaboration-projects.js",
    "app-collaboration-members.js",
    "app-collaboration.js",
)

# New zh -> en labels to be merged into static/app-i18n-dict-collaboration.js by caller.
NEW_ZH_TO_EN = r"""
<script>
window.__VIBEONE_ZH_TO_EN = Object.assign(window.__VIBEONE_ZH_TO_EN || {}, {
  '默认目录权限': 'Default Access',
  '适用于继承的主会话目录及可选默认工作目录': 'Applies to inherited parent and optional default workspace',
  '读写': 'Read/Write',
  '只读': 'Read-only',
  '默认只读': 'Default read-only',
  '额外授权项目': 'Additional Authorized Projects',
  '显式授权该成员可额外访问的项目路径与读写权限': 'Explicitly grant extra project paths with read or write access',
  '添加项目': 'Add project',
  '从已有项目快速添加...': 'Quick-add existing project...',
  '暂无额外授权项目': 'No additional projects authorized',
  '输入或选择项目绝对路径': 'Enter or choose project absolute path',
  '项目权限': 'Project access',
  '移除': 'Remove',
  '额外项目': 'Extra projects',
  '远端已授权项目': 'Remote Authorized Projects',
  '由远端设备预授权，此处不可修改权限': 'Preauthorized on the remote device; permissions cannot be changed here',
  '暂无可用目录': 'No available workspaces',
  '默认': 'Default',
  '远端项目': 'Remote projects',
});
</script>
"""

BODY = r"""
<script>
try { localStorage.setItem('vibeone_lang', 'zh'); } catch (_) {}
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const els = { chatList: $('main'), sidebarSessions: $('aside') };
const state = { currentProfile: 'codex', currentSessionId: 'root', itemsById: new Map() };
const profileDisplayName = (s) => s;
const escapeHtml = (s) => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
function closeSidebar() {}
function navigateToProfileSession() {}
function showToast() {}
let failNextSave = false;
let postedPayloads = [];
let serverState = {
  owner: true,
  mode: 'auto',
  strategy: 'balanced',
  fixed: false,
  other: false,
  child: false,
  tasks: [],
  links: [],
  agents: ['agy', 'peer-laptop'],
  choices: [
    {
      name: 'agy',
      engine: 'agy',
      busy: false,
      projects: ['/repo/web', '/repo/api', '/repo/docs', '/repo/shared', '/repo/<img src=x>'],
      models: [{ id: 'gemini-2.5-pro', name: 'Gemini 2.5 Pro' }],
    },
    {
      name: 'agy2',
      engine: 'codex',
      busy: false,
      projects: [],
    },
    {
      name: 'peer-laptop',
      engine: 'agy',
      busy: false,
      device_id: 'dev-laptop-1',
      label: 'Laptop · agy',
      workdir: '/remote/proj-a',
      workspaces: [
        { id: 'grant-a', workdir: '/remote/proj-a', access: 'write' },
        { id: 'grant-b', workdir: '/remote/proj-b', access: 'read' },
        { id: 'grant-xss', workdir: '/remote/<b>safe</b>', access: 'read' },
      ],
      models: [{ id: 'm1', name: 'Remote Model' }],
    },
  ],
  members: {
    agy: {
      name: '前端助手',
      workdir: '/repo/web',
      model: 'gemini-2.5-pro',
      role: '研发',
      reuse: true,
      device_id: 'local',
      access: 'read',
      workspaces: [
        { workdir: '/repo/api', access: 'write' },
        { workdir: '/repo/docs', access: 'read' },
      ],
    },
    'peer-laptop': {
      name: 'Laptop · agy',
      workdir: '/remote/proj-a',
      model: 'm1',
      role: '远端',
      reuse: true,
      device_id: 'dev-laptop-1',
      access: 'write',
      workspaces: [],
    },
  },
};
let apiFetch = async (url, opts = {}) => {
  if (opts.method === 'POST') {
    const body = JSON.parse(opts.body);
    postedPayloads.push(body);
    if (failNextSave) {
      failNextSave = false;
      return { ok: false, status: 409, json: async () => ({ detail: 'busy' }) };
    }
    const cleanMembers = {};
    for (const [k, v] of Object.entries(body.members || {})) {
      const copy = Object.assign({}, v);
      delete copy.reset;
      cleanMembers[k] = copy;
    }
    serverState = Object.assign({}, serverState, {
      mode: body.mode,
      strategy: body.strategy,
      agents: body.agents,
      members: cleanMembers,
    });
    return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(serverState)) };
  }
  const compact = String(url).includes('compact=true');
  const snap = JSON.parse(JSON.stringify(serverState));
  if (compact) {
    snap.choices = [];
    delete snap.members;
  }
  return { ok: true, status: 200, json: async () => snap };
};
window.onerror = (msg) => { document.body.dataset.error = String(msg); };
</script>
"""

CHECKS = r"""
<script>
function check(cond, label) { if (!cond) throw new Error(label); }
const wait = () => new Promise((r) => setTimeout(r, 25));
window.addEventListener('load', async () => {
  try {
    await wait();
    await openCollabModal();
    await wait();

    // 1. Persisted local member renders access/projects summary tags & controls
    const agySum = $('[data-collab-member-summary="agy"]');
    check(agySum.textContent.includes('默认只读'), 'local default read-only tag');
    check(agySum.textContent.includes('额外项目') && agySum.textContent.includes('+2'), 'local extra count tag');

    $('[data-collab-member-toggle="agy"]').click();
    const agyCard = $('[data-collab-member-card="agy"]');
    check(!agyCard.querySelector('img'), 'local choice.projects xss escaped');

    const agyAccess = $('[data-collab-member-field="access"][data-profile="agy"]');
    const agyWorkdir = $('[data-collab-member-field="workdir"][data-profile="agy"]');
    check(agyAccess && agyAccess.value === 'read', 'loaded default access read');
    check(agyWorkdir && agyWorkdir.value === '/repo/web', 'loaded default workdir');
    check(agyWorkdir.getAttribute('placeholder') === '留空继承主会话目录', 'workdir placeholder preserved');
    check($$('#projects-agy option').length === 5, 'datalist populated from choice.projects');

    const rows0 = $$('[data-collab-projects-list="agy"] [data-collab-project-row]');
    check(rows0.length === 2, 'loaded 2 extra workspaces');
    check($('[data-collab-project-field="workdir"][data-profile="agy"][data-index="0"]').value === '/repo/api', 'row 0 path');
    check($('[data-collab-project-field="access"][data-profile="agy"][data-index="0"]').value === 'write', 'row 0 write');
    check($('[data-collab-project-field="workdir"][data-profile="agy"][data-index="1"]').value === '/repo/docs', 'row 1 path');
    check($('[data-collab-project-field="access"][data-profile="agy"][data-index="1"]').value === 'read', 'row 1 read');

    // Quick-pick omits already-added /repo/api and /repo/docs
    const pick0 = $('[data-collab-project-pick="agy"]');
    const pickVals0 = Array.from(pick0.options).map((o) => o.value).filter(Boolean);
    check(!pickVals0.includes('/repo/api') && !pickVals0.includes('/repo/docs') && pickVals0.includes('/repo/shared'), 'quick-pick filters existing');

    // 2. Quick-pick adds project, Add button adds blank row & focuses, Remove removes row
    pick0.value = '/repo/shared';
    pick0.dispatchEvent(new Event('change', { bubbles: true }));
    check($$('[data-collab-projects-list="agy"] [data-collab-project-row]').length === 3, 'quick-pick appended row');
    check($('[data-collab-project-field="workdir"][data-profile="agy"][data-index="2"]').value === '/repo/shared', 'quick-pick value');
    check($('[data-collab-project-field="access"][data-profile="agy"][data-index="2"]').value === 'read', 'quick-pick default read');
    check($('[data-collab-member-summary="agy"]').textContent.includes('+3'), 'summary updated to +3');

    // Remove /repo/docs (index 1)
    $('[data-collab-project-remove="agy"][data-index="1"]').click();
    check($$('[data-collab-projects-list="agy"] [data-collab-project-row]').length === 2, 'row removed');
    check(Array.from($('[data-collab-project-pick="agy"]').options).some((o) => o.value === '/repo/docs'), 'removed path returned to quick-pick');

    // Click Add project -> creates blank row and focuses it
    $('[data-collab-project-add="agy"]').click();
    const addedInput = $('[data-collab-project-field="workdir"][data-profile="agy"][data-index="2"]');
    check(addedInput && document.activeElement === addedInput, 'add focuses new path input');
    addedInput.value = '/repo/custom';
    addedInput.dispatchEvent(new Event('input', { bubbles: true }));
    const addedAccess = $('[data-collab-project-field="access"][data-profile="agy"][data-index="2"]');
    addedAccess.value = 'write';
    addedAccess.dispatchEvent(new Event('change', { bubbles: true }));

    // Add duplicate path and blank row to test dedupe + empty filter on save
    $('[data-collab-project-add="agy"]').click();
    const dupInput = $('[data-collab-project-field="workdir"][data-profile="agy"][data-index="3"]');
    dupInput.value = '  /repo/shared  ';
    dupInput.dispatchEvent(new Event('input', { bubbles: true }));
    const dupAccess = $('[data-collab-project-field="access"][data-profile="agy"][data-index="3"]');
    dupAccess.value = 'write';
    dupAccess.dispatchEvent(new Event('change', { bubbles: true }));
    $('[data-collab-project-add="agy"]').click(); // index 4 left blank

    // Toggle default access read -> write -> read updates summary tag live
    agyAccess.value = 'write';
    agyAccess.dispatchEvent(new Event('change', { bubbles: true }));
    check(!$('[data-collab-member-summary="agy"]').textContent.includes('默认只读'), 'default write hides read-only tag');
    agyAccess.value = 'read';
    agyAccess.dispatchEvent(new Event('change', { bubbles: true }));
    check($('[data-collab-member-summary="agy"]').textContent.includes('默认只读'), 'default read restores read-only tag');

    // Clear optional default workdir (inherit parent) while keeping default access = read
    agyWorkdir.value = '';
    agyWorkdir.dispatchEvent(new Event('input', { bubbles: true }));

    // 3. Remote member: dropdown only from choices, NO permission modification controls
    $('[data-collab-member-toggle="peer-laptop"]').click();
    const remoteCard = $('[data-collab-member-card="peer-laptop"]');
    check(!remoteCard.querySelector('b'), 'remote workspace xss escaped');
    const remoteDir = $('[data-collab-member-field="workdir"][data-profile="peer-laptop"]');
    check(remoteDir && remoteDir.tagName === 'SELECT', 'remote workdir is select');
    check(remoteDir.options.length === 3 && remoteDir.value === '/remote/proj-a', 'remote options match choice.workspaces');
    check(!remoteCard.querySelector('[data-collab-member-field="access"]'), 'no remote default access edit');
    check(!remoteCard.querySelector('[data-collab-project-add]'), 'no remote add button');
    check(!remoteCard.querySelector('[data-collab-project-pick]'), 'no remote pick select');
    check(!remoteCard.querySelector('[data-collab-project-field]'), 'no remote editable project fields');
    check(!remoteCard.querySelector('[data-collab-project-remove]'), 'no remote remove button');
    const remoteRows = $$('[data-collab-remote-workspaces="peer-laptop"] [data-collab-remote-ws]');
    check(remoteRows.length === 3, 'remote read-only list renders 3 workspaces');
    check(!remoteRows[0].querySelector('[data-collab-remote-default]').classList.contains('hidden'), 'proj-a marked default');
    check(remoteRows[1].querySelector('[data-collab-remote-default]').classList.contains('hidden'), 'proj-b not default');

    // Switch remote default workdir to special-char path then to /remote/proj-b (read-only)
    remoteDir.value = '/remote/<b>safe</b>';
    remoteDir.dispatchEvent(new Event('change', { bubbles: true }));
    check(!remoteRows[2].querySelector('[data-collab-remote-default]').classList.contains('hidden'), 'special-char remote row marked default');
    remoteDir.value = '/remote/proj-b';
    remoteDir.dispatchEvent(new Event('change', { bubbles: true }));
    check($('[data-collab-member-summary="peer-laptop"]').textContent.includes('只读'), 'remote summary reflects proj-b access');
    check(remoteRows[0].querySelector('[data-collab-remote-default]').classList.contains('hidden'), 'proj-a unmarked default');
    check(!remoteRows[1].querySelector('[data-collab-remote-default]').classList.contains('hidden'), 'proj-b marked default');
    check(remoteRows[2].querySelector('[data-collab-remote-default]').classList.contains('hidden'), 'special-char row unmarked default');

    // 4. Polling preservation (local focus + unsaved rows + remote selection)
    const blankRowInput = $('[data-collab-project-field="workdir"][data-profile="agy"][data-index="4"]');
    blankRowInput.focus();
    serverState.choices[0].busy = true;
    serverState.choices[2].busy = true;
    await fetchCollabStatus({ compact: false, keepDraft: true });
    check(document.activeElement === blankRowInput, 'extra project input keeps focus across poll');
    check($('[data-collab-project-field="workdir"][data-profile="agy"][data-index="2"]').value === '/repo/custom', 'local extra edits kept on poll');
    check($('[data-collab-member-field="workdir"][data-profile="peer-laptop"]').value === '/remote/proj-b', 'remote selection kept on poll');
    check($('[data-collab-busy="agy"]').textContent === '忙碌', 'busy updated in place');

    // Compact poll must not wipe drafts
    collabMembers.sync({ mode: 'auto', agents: ['agy', 'peer-laptop'], choices: [] }, true);
    check(collabMembers.getDraft('agy').workspaces.length === 5, 'compact sync preserves local workspaces');
    check(collabMembers.getDraft('peer-laptop').workdir === '/remote/proj-b', 'compact sync preserves remote workdir');

    // Poll where remote choices gain a new workspace -> keeps selected /remote/proj-b
    serverState.choices[2].workspaces.push({ id: 'grant-c', workdir: '/remote/proj-c', access: 'write' });
    await fetchCollabStatus({ compact: false, keepDraft: true });
    check($('[data-collab-member-field="workdir"][data-profile="peer-laptop"]').options.length === 4, 'remote dropdown grew to 4');
    check($('[data-collab-member-field="workdir"][data-profile="peer-laptop"]').value === '/remote/proj-b', 'remote kept valid selection');

    // 5. Bilingual en <-> zh including dynamic Add while in English
    window.setVibeOneLang('en');
    await wait();
    const liveAgy = $('[data-collab-member-card="agy"]');
    const liveRemote = $('[data-collab-member-card="peer-laptop"]');
    check(liveAgy.textContent.includes('Default Access') && liveAgy.textContent.includes('Additional Authorized Projects'), 'en local labels');
    check(liveAgy.textContent.includes('Default read-only') && liveAgy.textContent.includes('Extra projects'), 'en local summary tags');
    check($('[data-collab-member-field="access"][data-profile="agy"]').options[0].textContent.trim() === 'Read/Write', 'en write option');
    check($('[data-collab-member-field="access"][data-profile="agy"]').options[1].textContent.trim() === 'Read-only', 'en read option');
    check(liveRemote.textContent.includes('Remote Authorized Projects'), 'en remote section label');
    check(liveRemote.textContent.includes('Preauthorized on the remote device; permissions cannot be changed here'), 'en remote readonly note');
    check(liveRemote.textContent.includes('Default') && liveRemote.textContent.includes('Read-only'), 'en remote badges');

    // Click Add while in English -> new row translated dynamically
    $('[data-collab-project-add="agy"]').click();
    await wait();
    const enAdded = $('[data-collab-project-field="workdir"][data-profile="agy"][data-index="5"]');
    check(enAdded.getAttribute('placeholder') === 'Enter or choose project absolute path', 'en dynamic row placeholder');
    check($('[data-collab-project-remove="agy"][data-index="5"]').textContent.trim() === 'Remove', 'en dynamic remove');
    $('[data-collab-project-remove="agy"][data-index="5"]').click();

    window.setVibeOneLang('zh');
    await wait();
    check($('[data-collab-member-card="agy"]').textContent.includes('默认目录权限'), 'zh restored');
    check($('[data-collab-project-field="workdir"][data-profile="agy"][data-index="0"]').getAttribute('placeholder') === '输入或选择项目绝对路径', 'zh placeholder restored');

    // 6. Local member without projects (agy2) defaults to access=write, no quick-pick, can add manual path
    $('[data-collab-agent="agy2"]').click();
    $('[data-collab-member-toggle="agy2"]').click();
    check($('[data-collab-member-field="access"][data-profile="agy2"]').value === 'write', 'default access write');
    check(!$('[data-collab-project-pick="agy2"]'), 'no quick-pick when choice.projects empty');
    check($('[data-collab-projects-empty="agy2"]'), 'empty projects hint shown');
    $('[data-collab-member-field="access"][data-profile="agy2"]').value = 'read';
    $('[data-collab-member-field="access"][data-profile="agy2"]').dispatchEvent(new Event('change', { bubbles: true }));
    check($('[data-collab-member-summary="agy2"]').textContent.includes('默认只读'), 'agy2 default read-only tag');
    // Uncheck & recheck agy2 keeps draft
    $('[data-collab-agent="agy2"]').click();
    $('[data-collab-agent="agy2"]').click();
    check($('[data-collab-member-field="access"][data-profile="agy2"]').value === 'read', 'recheck preserves access draft');
    $('[data-collab-agent="agy2"]').click(); // unselect agy2 before save

    // 7. Failed save keeps all drafts (including blank row)
    failNextSave = true;
    await saveCollabSettings();
    check($$('[data-collab-projects-list="agy"] [data-collab-project-row]').length === 5, 'failed save keeps unsaved rows');
    check($('[data-collab-member-field="workdir"][data-profile="peer-laptop"]').value === '/remote/proj-b', 'failed save keeps remote workdir');

    // 8. Successful save sends clean access + deduplicated non-empty workspaces + remote workdir
    await saveCollabSettings();
    const saved = postedPayloads[postedPayloads.length - 1];
    check(saved.members.agy.workdir === '' && saved.members.agy.access === 'read', 'saved local default workdir+access');
    check(
      JSON.stringify(saved.members.agy.workspaces) === JSON.stringify([
        { workdir: '/repo/api', access: 'write' },
        { workdir: '/repo/shared', access: 'write' },
        { workdir: '/repo/custom', access: 'write' },
      ]),
      'saved local deduplicated non-empty workspaces: ' + JSON.stringify(saved.members.agy.workspaces)
    );
    check(
      saved.members['peer-laptop'].device_id === 'dev-laptop-1' &&
      saved.members['peer-laptop'].workdir === '/remote/proj-b' &&
      saved.members['peer-laptop'].access === 'read' &&
      Array.isArray(saved.members['peer-laptop'].workspaces) &&
      saved.members['peer-laptop'].workspaces.length === 0,
      'saved remote payload'
    );
    // Blank row dropped after server response sync
    check($$('[data-collab-projects-list="agy"] [data-collab-project-row]').length === 3, 'synced 3 persisted workspaces');

    const dynamicChoice = {...serverState.choices[2], workdir:''};
    const draftWithoutDefault = {workdir:'/revoked'};
    collabProjects.syncChoiceDraft(dynamicChoice, draftWithoutDefault);
    check(draftWithoutDefault.workdir === '', 'no implicit first project');
    check(collabProjects.applyPayload({},dynamicChoice,draftWithoutDefault).workdir === '', 'preserve dynamic selection');
    check(collabProjects.renderWorkdirField('remote',dynamicChoice,draftWithoutDefault,false,escapeHtml).includes('委派时选择项目'), 'dynamic option');
    // 9. Revoking currently selected remote workspace on poll falls back to remaining choice
    serverState.choices[2].workspaces = [{ id: 'grant-a', workdir: '/remote/proj-a', access: 'write' }];
    await fetchCollabStatus({ compact: false, keepDraft: true });
    check($('[data-collab-member-field="workdir"][data-profile="peer-laptop"]').value === '/remote/proj-a', 'revoked remote workdir falls back');

    // 10. Fixed mode disables all project authorization controls & zero overflow
    serverState.fixed = true;
    await fetchCollabStatus({ compact: false, keepDraft: false });
    check($('[data-collab-member-field="access"][data-profile="agy"]').disabled, 'fixed disables access');
    check($('[data-collab-project-add="agy"]').disabled, 'fixed disables add');
    check($('[data-collab-project-pick="agy"]').disabled, 'fixed disables pick');
    check($('[data-collab-project-field="workdir"][data-profile="agy"][data-index="0"]').disabled, 'fixed disables row input');
    check($('[data-collab-project-field="access"][data-profile="agy"][data-index="0"]').disabled, 'fixed disables row access');
    check($('[data-collab-project-remove="agy"][data-index="0"]').disabled, 'fixed disables row remove');
    check($('[data-collab-member-field="workdir"][data-profile="peer-laptop"]').disabled, 'fixed disables remote select');
    check(document.body.scrollWidth <= window.innerWidth, 'no horizontal overflow');

    document.body.dataset.result = 'pass';
  } catch (e) {
    document.body.dataset.error = e && e.stack ? e.message : String(e);
  }
});
</script>
"""


def build_page():
    dict_js = (ROOT / "static/app-i18n-dict-collaboration.js").read_text(encoding="utf-8")
    rest_js = "\n;\n".join((ROOT / "static" / name).read_text(encoding="utf-8") for name in SCRIPTS[1:])
    template = (ROOT / "templates/modals-collaboration.html").read_text(encoding="utf-8")
    head = (
        '<!doctype html><meta charset="utf-8">'
        '<style>*{box-sizing:border-box}body{margin:0;background:#090f19;color:white;font:14px system-ui}'
        '.hidden{display:none}button{font:inherit;background:none;border:none;color:inherit}</style>'
        '<header><span id="header-dir"></span></header>'
        '<aside></aside><main></main>'
    )
    return head + template + BODY + "<script>" + dict_js + "</script>" + NEW_ZH_TO_EN + "<script>" + rest_js + "</script>" + CHECKS


class CollaborationProjectsUiTests(unittest.TestCase):
    def test_file_line_limits(self):
        for rel in ("static/app-collaboration-projects.js", "static/app-collaboration-members.js"):
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 500, f"{rel} has {len(lines)} lines")

    def test_project_authorization_desktop_and_mobile(self):
        with tempfile.TemporaryDirectory() as d:
            html = Path(d) / "projects.html"
            html.write_text(build_page(), encoding="utf-8")
            for width in (375, 1100):
                with self.subTest(width=width):
                    res = subprocess.run([
                        browser(), "--headless", "--use-mock-keychain", "--disable-background-networking",
                        "--disable-gpu", "--user-data-dir=" + d, "--no-first-run",
                        "--virtual-time-budget=800", f"--window-size={width},820",
                        "--dump-dom", html.as_uri(),
                    ], capture_output=True, text=True, timeout=30, check=True)
                    body = res.stdout.split("<body", 1)[-1].split(">", 1)[0]
                    self.assertIn('data-result="pass"', body, body)
                    self.assertNotIn("data-error", body, body)


if __name__ == "__main__":
    unittest.main()
