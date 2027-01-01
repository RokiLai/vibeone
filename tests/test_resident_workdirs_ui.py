import unittest

if __package__:
    from .test_collaboration_folder import _build_browser_html, _run_browser_html
else:
    from test_collaboration_folder import _build_browser_html, _run_browser_html


class ResidentWorkdirsUI(unittest.TestCase):
    def test_pin_unpin_reload_failure_and_switch(self):
        setup = """
let paths = [], writes = [], fail = false, unblock;
const errors = [];
showToast = (message, error) => { if (error) errors.push(message); };
function isGeneralWorkdir(cwd) { return cwd === '/general'; }
async function apiFetch(url, init) {
  if (url === '/api/sessions/resident-workdir') {
    const body = JSON.parse(init.body);
    writes.push(body);
    if (fail) return {ok:false, status:500};
    if (writes.length === 4) await new Promise(resolve => { unblock = resolve; });
    paths = body.resident ? [body.workdir] : [];
  }
  return {ok:true, json:async () => ({current_profile:'agy2', resident_workdirs:paths,
    sessions:[{session_id:'parent_1', cwd:'/tmp/proj', title:'project'},
              {session_id:'second', cwd:'/general', title:'general'}]})};
}
"""
        checks = """
await loadSidebarSessions(true);
const pin = () => document.querySelector('[data-sb-action="resident-dir"]');
const moreBtn = () => document.querySelector('[data-sb-action="dir-menu-toggle"][data-cwd="/tmp/proj"]');
const projMenu = () => moreBtn()?.parentElement?.querySelector('.sb-dir-menu');
const order = () => Array.from(document.querySelectorAll('[data-sb-action="toggle-dir"]')).map(b => b.dataset.cwd).join();
const original = order();
check(document.querySelectorAll('[data-sb-action="resident-dir"]').length === 1, 'general excluded');
check(moreBtn() && projMenu() && !projMenu().classList.contains('is-open'), 'menu closed initially');
moreBtn().click();
check(projMenu().classList.contains('is-open') && moreBtn().getAttribute('aria-expanded') === 'true', 'menu opens on toggle');
document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
check(!projMenu().classList.contains('is-open') && moreBtn().getAttribute('aria-expanded') === 'false', 'menu closes on escape');
moreBtn().click();
check(projMenu().classList.contains('is-open'), 'menu reopens');
check(pin().getAttribute('aria-pressed') === 'false', 'initially off');
pin().click(); pin().click(); await wait(20);
check(writes.length === 1 && writes[0].resident && writes[0].profile === 'agy2' &&
      writes[0].workdir === '/tmp/proj', 'idempotent profile change');
check(pin().getAttribute('aria-pressed') === 'true' && order() === original, 'pin without sorting');
check(Boolean(document.querySelector('[data-sb-resident-badge="1"]')), 'resident badge visible on header');
check(!projMenu().classList.contains('is-open'), 'menu closed after action');
check(Boolean(document.querySelector('[data-sb-action="batch-dir"]')), 'manual archive stays available');
pin().click(); await wait(20);
check(!writes[1].resident && pin().getAttribute('aria-pressed') === 'false', 'unpin');
check(!document.querySelector('[data-sb-resident-badge="1"]'), 'resident badge removed on unpin');
fail = true; pin().click(); await wait(20);
check(errors.length === 1 && pin().getAttribute('aria-pressed') === 'false', 'failed write');
fail = false; paths = ['/tmp/proj']; await loadSidebarSessions(true);
check(pin().getAttribute('aria-pressed') === 'true', 'other device update');
pin().click(); state.currentProfile = 'codex'; unblock(); await wait(20);
renderSidebarSessions({force:true});
check(!pin() && state.residentDirs.paths.has('/tmp/proj'), 'late reply ignored across profiles');
"""
        result = _run_browser_html(_build_browser_html(setup, checks), "resident.html")
        self.assertNotIn("data-error", result)
        self.assertIn('data-result="pass"', result)
