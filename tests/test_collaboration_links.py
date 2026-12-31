"""Exercise the real collaboration scripts and template in a local headless browser."""
import os
import pwd
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def browser():
    roots = []
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        roots.append(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]))
    roots.append(Path.home() / "Library/Caches/ms-playwright")
    try:
        roots.append(Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library/Caches/ms-playwright")
    except Exception:
        pass
    for root in roots:
        cached = sorted(root.glob("chromium_headless_shell-*/*/chrome-headless-shell"))
        if cached:
            return str(cached[-1])
    return (shutil.which("chromium") or shutil.which("google-chrome")
            or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def page():
    scripts = "\n".join((ROOT / "static" / name).read_text(encoding="utf-8") for name in (
        "app-collaboration-groups.js", "app-collaboration-ui.js", "app-collaboration-links.js", "app-collaboration.js"))
    template = (ROOT / "templates/modals-collaboration.html").read_text(encoding="utf-8")
    return """<!doctype html><meta charset="utf-8">
<style>*{box-sizing:border-box}body{margin:0;background:#090f19;color:white;font:14px system-ui}
.hidden{display:none}button{font:inherit;background:none;border:none;color:inherit}
aside{width:280px;padding:10px}main{max-width:740px;margin:auto;padding:12px}
[data-item-type=user]{text-align:right;padding:12px}</style>
<header><span id="header-dir"></span></header>
<aside><div><button data-sb-action="open-session" data-sid="root">开发登录功能</button>
<button data-sb-action="remove-session"></button></div></aside>
<main><div data-item-type="user" data-item-id="u1">检查项目</div>
<div data-item-type="user" data-item-id="u2">分工实现登录功能</div></main>
<footer><div id="composer-card"></div></footer>""" + template + """
<script>
const $ = s => document.querySelector(s);
const els = {chatList:$('main'),sidebarSessions:$('aside')};
const state = {currentProfile:'codex', currentSessionId:'root',
    itemsById:new Map([['u1',{ts:1}],['u2',{ts:5}]])};
const now = Math.floor(Date.now()/1000);
const task = (id,title,status,created,agent) => ({parent:'root',agent,task_id:id,
  session_id:'s'+id, title, status, created, updated:created+20});
const links = [task('2','实现登录页面','submitted',now-59,'local/agy2'),
 task('1','开发登录接口','running',now-91,'local/agy'),
 task('0','检查 <img src=x>','completed',2,'local/agy')];
let data = {links,tasks:links,owner:true,mode:'auto',choices:[{name:'agy'}],agents:['agy']};
let apiFetch = async () => ({ok:true,json:async()=>data});
const profileDisplayName = s=>s;
const escapeHtml = s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
let destination;
function closeSidebar(){}
function navigateToProfileSession(p,s){destination=[p,s].join('/')}
window.onerror = msg=>document.body.dataset.error=msg;
</script><script>""" + scripts + """</script><script>
function check(value,label){ if(!value) throw Error(label); }
const wait = ()=>new Promise(resolve=>setTimeout(resolve,20));
window.addEventListener('load',async()=>{
 try {
  await wait();
  check($('.cl-tree[open] .cl-worker') && $('#collab-live-bar'), 'branches and live bar');
  check(!$('.cl-card'), 'no in-chat card');
  check($('#collab-live-bar time').textContent, 'live bar clock');
  check(document.body.scrollWidth<=innerWidth,'viewport');
  check(!$('#collab-links'), 'no top nav in lead view');
  check($('.cl-tree .cl-worker').style.cssText.includes('--agent:'),'stable color');
  if(location.hash==='#preview') return;
  $('.cl-tree .cl-worker').click();
  check(destination==='agy2/s2','sidebar navigation');
  $('#collab-live-bar').click();
  await wait();
  check($('.cl-focused')?.dataset.linkDetail==='1','details');
  const settingsTab = $('[data-collab-tab="settings"]');
  const settingsVisible = () => settingsTab.getAttribute('aria-selected') === 'true'
    && !$('#collab-config-section').classList.contains('hidden')
    && $('#collab-tasks-section').classList.contains('hidden');
  settingsTab.querySelector('span').click();
  check(settingsVisible(), 'live bar settings click');
  await fetchCollabStatus({compact:false, keepDraft:true});
  check(settingsVisible(), 'settings after poll');
  $('[data-collab-tab="tasks"]').click();
  check(!$('#collab-tasks-section').classList.contains('hidden'), 'return to tasks');
  closeCollabModal();
  $('#collab-live-bar').click();
  await wait();
  check($('.cl-focused')?.dataset.linkDetail==='1','refocus on reopen');
  closeCollabModal();
  links[1].status='completed';
  links[0].status='completed';
  collabLinks.render(data);
  check(!$('#collab-live-bar') && !$('.cl-tree[open]'),'automatic hide and collapse');
  links[0].status='running'; links[0].revised=1;
  collabLinks.render(data);
  check($('.cl-tree[open]').textContent.includes('返工') && $('#collab-live-bar'),'revision');
  state.currentSessionId='s1'; state.currentProfile='agy';
  data={child:true,links,parent:{profile:'codex',session_id:'root',title:'root'},tasks:[]};
  collabLinks.render(data);
  check(!$('.cl-card') && $('.cl-parent') && !$('.cl-tab'),'child view');
  $('.cl-parent').click();
  check(destination==='codex/root','parent navigation');
  state.currentSessionId='unrelated';
  collabLinks.render(null);
  check(!$('#collab-links') && !$('.cl-tree'),'cleanup');
  let finish;
  apiFetch = async () => ({ok:true,json:()=>new Promise(resolve=>{finish=resolve})});
  const stale = fetchCollabStatus({compact:true});
  await wait();
  state.currentSessionId='new-session';
  apiFetch = async () => ({ok:true,json:async()=>({links:[],tasks:[],mode:'off'})});
  _checkCollabSessionChanged();
  await wait();
  finish(data);
  await stale;
  await wait();
  check(_collab.data?.mode==='off' && !$('#collab-links'),'stale response');
  document.body.dataset.result='pass';
 } catch(e){document.body.dataset.error=e.message;}
});
</script>"""


class CollaborationLinksTests(unittest.TestCase):
    def test_mobile_and_desktop(self):
        with tempfile.TemporaryDirectory() as d:
            html = Path(d) / "test.html"
            html.write_text(page(), encoding="utf-8")
            for width in (375, 1100):
                with self.subTest(width=width):
                    result = subprocess.run([
                        browser(), "--headless", "--use-mock-keychain", "--disable-background-networking",
                        "--disable-gpu", "--user-data-dir=" + d, "--no-first-run",
                        "--virtual-time-budget=300", f"--window-size={width},820",
                        "--dump-dom", html.as_uri(),
                    ], capture_output=True, text=True, timeout=20, check=True)
                    body = result.stdout.split("<body", 1)[-1].split(">", 1)[0]
                    self.assertIn('data-result="pass"', body)
                    self.assertNotIn("data-error", body)
