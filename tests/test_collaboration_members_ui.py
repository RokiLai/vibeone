"""Bilingual collaboration member settings UI tests in a local headless browser."""
import json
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
    "app-collaboration-members.js",
    "app-collaboration.js",
)

BODY = r"""
<script>
try { localStorage.setItem('vibeone_lang', 'zh'); } catch (_) {}
const $ = (s) => document.querySelector(s);
const els = { chatList: $('main'), sidebarSessions: $('aside') };
const state = { currentProfile: 'codex', currentSessionId: 'root', itemsById: new Map() };
const profileDisplayName = (s) => s;
const escapeHtml = (s) => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
function closeSidebar() {}
function navigateToProfileSession() {}
let toasts = [];
function showToast(msg, err) { toasts.push({ msg, err: Boolean(err) }); }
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
  agents: ['agy', 'agy3'],
  choices: [
    {
      name: 'agy',
      engine: 'agy',
      busy: false,
      models: [
        { id: 'gemini-2.5-pro', name: 'Gemini 2.5 Pro' },
        { id: 'gemini-2.5-flash', name: 'Gemini 2.5 Flash' },
      ],
    },
    { name: 'agy2', engine: 'codex', busy: false },
    {
      name: 'agy3',
      engine: 'agy',
      busy: true,
      models: [{ id: 'm-known', name: 'Known <img src=x> Model' }],
    },
  ],
  members: {
    agy: {
      name: '前端助手',
      workdir: '/repo/web',
      model: 'gemini-2.5-pro',
      role: '界面与测试',
      reuse: true,
      device_id: 'local',
    },
    agy3: {
      name: '<b>Audit</b>',
      workdir: '/repo/audit',
      model: 'legacy-model-id',
      role: '代码审计',
      reuse: false,
      device_id: 'local',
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

    // 1. Loaded noncompact members render summary tags & expand panel cleanly
    const agyCard = $('[data-collab-member-card="agy"]');
    check(agyCard && agyCard.textContent.includes('前端助手'), 'summary alias');
    check(agyCard.textContent.includes('Gemini 2.5 Pro'), 'summary model label');
    check(agyCard.textContent.includes('复用上下文'), 'summary reuse');
    check(!$('[data-collab-member-panel="agy"]'), 'collapsed by default');

    // Expand agy and agy3
    $('[data-collab-member-toggle="agy"]').click();
    $('[data-collab-member-toggle="agy3"]').click();
    check($('[data-collab-member-panel="agy"]'), 'agy expanded');
    check($('[data-collab-member-panel="agy3"]'), 'agy3 expanded');
    check(!$('[data-collab-member-card="agy3"] img') && !$('[data-collab-member-card="agy3"] b'), 'xss escaped');

    // Verify agy inputs and select options
    const agyName = $('[data-collab-member-field="name"][data-profile="agy"]');
    const agyWorkdir = $('[data-collab-member-field="workdir"][data-profile="agy"]');
    const agyModel = $('[data-collab-member-field="model"][data-profile="agy"]');
    const agyRole = $('[data-collab-member-field="role"][data-profile="agy"]');
    const agyReuse = $('[data-collab-member-field="reuse"][data-profile="agy"]');
    const agyReset = $('[data-collab-member-field="reset"][data-profile="agy"]');
    check(agyName.value === '前端助手', 'loaded name');
    check(agyWorkdir.value === '/repo/web', 'loaded workdir');
    check(agyModel.tagName === 'SELECT' && agyModel.value === 'gemini-2.5-pro', 'loaded model select');
    check(agyModel.options.length === 3, 'auto + 2 models');
    check(agyRole.value === '界面与测试' && agyReuse.checked && !agyReset.checked, 'loaded role/reuse/reset');

    // Verify agy3 unknown saved model is preserved in select
    const agy3Model = $('[data-collab-member-field="model"][data-profile="agy3"]');
    check(agy3Model.tagName === 'SELECT' && agy3Model.value === 'legacy-model-id', 'preserved unknown model');

    // 2. Bilingual en <-> zh check
    window.setVibeOneLang('en');
    await wait();
    check(agyModel.options[0].textContent.trim() === 'Auto', 'en auto option');
    check(agyModel.options[1].textContent.trim() === 'Gemini 2.5 Pro', 'en model skipped');
    check(agyWorkdir.getAttribute('placeholder') === 'Blank inherits parent workdir', 'en workdir placeholder');
    check($('[data-collab-member-toggle="agy"]').textContent.trim() === 'Collapse', 'en toggle');
    const liveAgyCard = $('[data-collab-member-card="agy"]');
    check(liveAgyCard.textContent.includes('Member Name') && liveAgyCard.textContent.includes('Reset context on save'), 'en labels');
    agyReset.checked = true;
    agyReset.dispatchEvent(new Event('change', { bubbles: true }));
    await wait();
    check($('[data-collab-member-summary="agy"]').textContent.includes('Context will reset'), 'en dynamic reset badge');
    agyReset.checked = false;
    agyReset.dispatchEvent(new Event('change', { bubbles: true }));
    window.setVibeOneLang('zh');
    await wait();
    check(agyModel.options[0].textContent.trim() === '自动选择', 'zh restored');
    check(agyWorkdir.getAttribute('placeholder') === '留空继承主会话目录', 'zh placeholder restored');

    // 3. Edit agy (clear workdir to inherit parent, arm reset), preserve across poll while focused
    agyWorkdir.focus();
    agyWorkdir.value = '';
    agyWorkdir.dispatchEvent(new Event('input', { bubbles: true }));
    agyModel.value = 'gemini-2.5-flash';
    agyModel.dispatchEvent(new Event('change', { bubbles: true }));
    agyRole.value = '前端主程';
    agyRole.dispatchEvent(new Event('input', { bubbles: true }));
    agyReset.checked = true;
    agyReset.dispatchEvent(new Event('change', { bubbles: true }));
    check($('[data-collab-member-summary="agy"]').textContent.includes('待重置上下文'), 'reset badge shown');

    // Compact fetch must not wipe existing member drafts
    collabMembers.sync({ mode: 'auto', agents: ['agy'], choices: [] }, true);
    check(collabMembers.getDraft('agy').model === 'gemini-2.5-flash' && collabMembers.getDraft('agy').reset === true, 'compact keeps draft');

    // Background poll with keepDraft:true and busy flip must NOT destroy focus or edits
    serverState.choices[0].busy = true;
    await fetchCollabStatus({ compact: false, keepDraft: true });
    check(document.activeElement === agyWorkdir, 'focus preserved across poll');
    check(agyWorkdir.value === '' && agyModel.value === 'gemini-2.5-flash' && agyReset.checked, 'draft preserved across poll');
    check($('[data-collab-busy="agy"]').textContent === '忙碌', 'busy updated in place');

    // Select agy2 (no models -> text input fallback) and unselect agy3
    const agy2Cb = $('[data-collab-agent="agy2"]');
    agy2Cb.checked = true;
    agy2Cb.dispatchEvent(new Event('change', { bubbles: true }));
    $('[data-collab-member-toggle="agy2"]').click();
    const agy2Model = $('[data-collab-member-field="model"][data-profile="agy2"]');
    check(agy2Model.tagName === 'INPUT', 'fallback text input when no models');
    agy2Model.value = 'custom-codex';
    agy2Model.dispatchEvent(new Event('input', { bubbles: true }));

    // Unchecking and re-checking agy2 preserves in-progress draft
    $('[data-collab-agent="agy2"]').click();
    check(!$('[data-collab-member-panel="agy2"]'), 'unchecked hides panel');
    $('[data-collab-agent="agy2"]').click();
    check($('[data-collab-member-field="model"][data-profile="agy2"]').value === 'custom-codex', 'recheck keeps draft');

    // Uncheck agy3 so it is excluded on save
    $('[data-collab-agent="agy3"]').click();

    // 4. Failed save keeps draft and reset:true
    failNextSave = true;
    await saveCollabSettings();
    check($('[data-collab-member-field="reset"][data-profile="agy"]').checked, 'failed save preserves reset');

    // 5. Successful save sends members alongside agents (only selected profiles)
    await saveCollabSettings();
    const saved = postedPayloads[postedPayloads.length - 1];
    check(Array.isArray(saved.agents) && saved.agents.length === 2, 'saved agents');
    check(Object.keys(saved.members).sort().join(',') === 'agy,agy2', 'only selected members');
    check(!('agy3' in saved.members), 'unselected agy3 omitted');
    check(
      saved.members.agy.name === '前端助手' &&
      saved.members.agy.workdir === '' &&
      saved.members.agy.model === 'gemini-2.5-flash' &&
      saved.members.agy.role === '前端主程' &&
      saved.members.agy.reuse === true &&
      saved.members.agy.device_id === 'local' &&
      saved.members.agy.reset === true,
      'agy member payload'
    );
    check(
      saved.members.agy2.name === '' &&
      saved.members.agy2.workdir === '' &&
      saved.members.agy2.model === 'custom-codex' &&
      saved.members.agy2.role === '' &&
      saved.members.agy2.reuse === false &&
      saved.members.agy2.device_id === 'local' &&
      !('reset' in saved.members.agy2),
      'agy2 defaults payload'
    );

    // Reset flag cleared after successful save
    check(!$('[data-collab-member-field="reset"][data-profile="agy"]').checked, 'reset cleared after save');
    await saveCollabSettings();
    const secondSave = postedPayloads[postedPayloads.length - 1];
    check(!('reset' in secondSave.members.agy), 'second save has no reset');

    // 6. Mode off sends empty agents and empty members
    $('[data-collab-mode="off"]').click();
    await saveCollabSettings();
    const offSave = postedPayloads[postedPayloads.length - 1];
    check(offSave.agents.length === 0 && Object.keys(offSave.members).length === 0, 'mode off clears members');

    // 7. Fixed mode disables member controls while allowing inspect
    serverState.mode = 'auto';
    serverState.agents = ['agy'];
    serverState.fixed = true;
    await fetchCollabStatus({ compact: false, keepDraft: false });
    check($('[data-collab-member-field="name"][data-profile="agy"]').disabled, 'fixed disables inputs');
    check(document.body.scrollWidth <= window.innerWidth, 'no horizontal overflow');

    document.body.dataset.result = 'pass';
  } catch (e) {
    document.body.dataset.error = e && e.stack ? e.message : String(e);
  }
});
</script>
"""


def build_page():
    scripts = "\n;\n".join((ROOT / "static" / name).read_text(encoding="utf-8") for name in SCRIPTS)
    template = (ROOT / "templates/modals-collaboration.html").read_text(encoding="utf-8")
    head = (
        '<!doctype html><meta charset="utf-8">'
        '<style>*{box-sizing:border-box}body{margin:0;background:#090f19;color:white;font:14px system-ui}'
        '.hidden{display:none}button{font:inherit;background:none;border:none;color:inherit}</style>'
        '<header><span id="header-dir"></span></header>'
        '<aside></aside><main></main>'
    )
    return head + template + BODY + "<script>" + scripts + "</script>" + CHECKS


class CollaborationMembersUiTests(unittest.TestCase):
    def test_manifest_registers_members_before_controller(self):
        manifest = json.loads((ROOT / "static/manifest-scripts.json").read_text(encoding="utf-8"))
        scripts = manifest["app_scripts"]
        self.assertIn("app-collaboration-members.js", scripts)
        self.assertLess(scripts.index("app-collaboration-members.js"), scripts.index("app-collaboration.js"))

    def test_member_settings_desktop_and_mobile(self):
        with tempfile.TemporaryDirectory() as d:
            html = Path(d) / "members.html"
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
