"""Task grouping for Agent Collaboration, exercised in a local headless browser."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser

SCRIPTS = ("app-collaboration-groups.js", "app-collaboration-ui.js",
           "app-collaboration-links.js", "app-collaboration.js")

BODY = r"""
<script>
const $ = s => document.querySelector(s);
const els = {chatList:$('main'),sidebarSessions:$('aside')};
const state = {currentProfile:'codex', currentSessionId:'root', itemsById:new Map([['u1',{ts:1}]])};
const now = Math.floor(Date.now()/1000);
const task = (id,title,status,extra) => Object.assign({parent:'root',agent:'local/agy',task_id:id,
  session_id:'s'+id,title,status,created:now-100,updated:now-50},extra||{});
let links = [
  task('1','[P1C] 邀请注册','running',{revisions:1,model:'m1'}),
  task('2','P1C: 认证接口','completed'),
  task('3','阶段2 - 收尾','completed',{created:now-900,updated:now-800}),
  task('4','独立任务','completed',{created:now-2000,updated:now-1900}),
  task('5','显式任务','submitted',{project:'多设备接入',group_id:'P9',group_title:'显式组'}),
];
let data = {links,tasks:links,owner:true,mode:'auto',choices:[{name:'agy'}],agents:['agy']};
let apiFetch = async () => ({ok:true,json:async()=>data});
const profileDisplayName = s=>s;
const escapeHtml = s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
function closeSidebar(){} function navigateToProfileSession(){}
window.onerror = msg=>document.body.dataset.error=msg;
</script>
"""

CHECKS = r"""
<script>
function check(v,l){ if(!v) throw Error(l); }
const wait = ()=>new Promise(r=>setTimeout(r,20));
window.addEventListener('load',async()=>{
 try {
  await wait();
  const r = resolveCollabTaskGroup;
  const ex = r({group_id:'P1C',group_title:'标题',project:'X',title:'whatever'});
  check(ex.groupId==='P1C' && ex.groupTitle==='标题' && ex.project==='X' && !ex.inferred,'explicit');
  for (const [t,id] of [['[P1B] a','P1B'],['P1C · a','P1C'],['P1C - a','P1C'],['P2: a','P2'],['Phase 1 a','P1'],['阶段1：a','P1'],['P1','P1']])
    check(r({title:t}).groupId===id && r({title:t}).inferred,'infer '+t);
  const u = r({title:'P1Cabc 普通'});
  check(u.ungrouped && u.key==='__ungrouped__' && u.label==='未分组','ungrouped');
  const gs = groupCollabTasks(links);
  check(gs.length===4 && gs[0].groupId==='P1C' && gs[3].ungrouped,'order '+gs.map(g=>g.key));
  const p1c = gs[0].stats;
  check(p1c.total===2 && p1c.completed===1 && p1c.active===1 && p1c.revisions===1 && p1c.defaultOpen && p1c.models[0]==='m1','stats');
  check(gs.find(g=>g.groupId==='P2').stats.defaultOpen===false,'default closed');
  await fetchCollabStatus({compact:false});
  _collab.modalOpen = true;
  $('#collab-modal').classList.remove('hidden');
  renderCollabModal();
  check($('.collab-summary-bar').textContent.includes('进行中'),'summary');
  const cards = [...document.querySelectorAll('.collab-group-card')];
  check(cards.length===4,'group cards');
  check(cards.find(c=>c.dataset.collabGroupKey==='P1C').open,'P1C open');
  check(!cards.find(c=>c.dataset.collabGroupKey==='P2').open,'P2 collapsed');
  check(cards.find(c=>c.dataset.collabGroupKey==='多设备接入::P9').textContent.includes('多设备接入'),'project tag');
  // user toggle is remembered
  const p2 = cards.find(c=>c.dataset.collabGroupKey==='P2');
  p2.open = true; await wait();
  check(_collab.groupOpenState.get('P2')===true,'toggle recorded');
  renderCollabModal();
  check($('[data-collab-group-key="P2"]').open,'toggle persisted');
  // focusDetail opens collapsed group
  $('[data-collab-group-key="__ungrouped__"]').open = false;
  _collab.groupOpenState.set('__ungrouped__', false);
  collabLinks.handle(Object.assign(document.createElement('button'),{}));
  const b = document.createElement('button'); b.dataset.linkShow='4'; document.body.append(b);
  collabLinks.handle(b);
  await wait();
  renderCollabModal();
  check($('[data-collab-group-key="__ungrouped__"]').open && $('.cl-focused')?.dataset.linkDetail==='4','focusDetail');
  // sidebar subtrees
  collabLinks.render(data);
  const subs = [...document.querySelectorAll('.cl-tree > .cl-subtree')];
  check(subs.length===4,'subtrees '+subs.length);
  check(subs.find(d=>d.textContent.includes('P1C')).open && !subs.find(d=>d.textContent.includes('P2')).open,'subtree defaults');
  // live bar above composer (no in-chat .cl-card)
  check(!$('.cl-card') && $('#collab-live-bar'), 'live bar shown without in-chat card');
  check($('#collab-live-bar').textContent.includes('P1C'), 'live bar shows active group');
  collabLinks.render({links:[links[1],links[2]],tasks:links,owner:true,mode:'auto'});
  check(!$('#collab-live-bar'), 'live bar hidden when all completed');
  // lead view omits top nav bar
  state.currentSessionId='root'; state.currentProfile='codex';
  collabLinks.render(data);
  check(!$('#collab-links'), 'lead view omits top nav bar');
  // child view only keeps "返回主控"
  state.currentSessionId='s1'; state.currentProfile='agy';
  collabLinks.render({child:true,links,parent:{profile:'codex',session_id:'root',title:'root'},tasks:[]});
  check($('#collab-links .cl-parent') && !$('#collab-links .cl-group-trigger') && !$('#collab-links .cl-tab'), 'child view only back to lead');
  document.body.dataset.result='pass';
 } catch(e){document.body.dataset.error=e.message;}
});
</script>
"""


def page():
    scripts = "\n".join((ROOT / "static" / n).read_text(encoding="utf-8") for n in SCRIPTS)
    template = (ROOT / "templates/modals-collaboration.html").read_text(encoding="utf-8")
    head = ('<!doctype html><meta charset="utf-8"><style>.hidden{display:none}</style>'
            '<header><span id="header-dir"></span></header>'
            '<aside><div><button data-sb-action="open-session" data-sid="root">root</button>'
            '<button data-sb-action="remove-session"></button></div></aside>'
            '<main><div data-item-type="user" data-item-id="u1">hi</div></main>'
            '<footer><div id="composer-card"></div></footer>')
    return head + template + BODY + "<script>" + scripts + "</script>" + CHECKS


class CollaborationGroupTests(unittest.TestCase):
    def test_grouping(self):
        with tempfile.TemporaryDirectory() as d:
            html = Path(d) / "test.html"
            html.write_text(page(), encoding="utf-8")
            out = subprocess.run([
                browser(), "--headless", "--use-mock-keychain", "--disable-gpu", "--user-data-dir=" + d,
                "--no-first-run", "--virtual-time-budget=500", "--window-size=1100,820",
                "--dump-dom", html.as_uri()], capture_output=True, text=True, timeout=30, check=True)
            body = out.stdout.split("<body", 1)[-1].split(">", 1)[0]
            self.assertIn('data-result="pass"', body, body)


if __name__ == "__main__":
    unittest.main()
