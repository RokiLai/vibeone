import subprocess
import tempfile
import unittest
from pathlib import Path

if __package__:
    from .test_collaboration_links import ROOT, browser, page
else:
    from test_collaboration_links import ROOT, browser, page


class Viewer(unittest.TestCase):
    def test_cards_device_and_history(self):
        html = page().split("function check(value,label)")[0]
        html += (ROOT / "static/app-collaboration-projects.js").read_text()
        html += (ROOT / "static/app-collaboration-members.js").read_text()
        html += (ROOT / "static/app-collaboration-viewer.js").read_text()
        html += """
        function check(value,label){if(!value)throw Error(label)}
        const wait = () => new Promise(r => setTimeout(r,25));
        window.addEventListener('load', async () => {
          try {
            await wait();
            links[0].remote = true;
            links[0].session_id = null;
            data.choices.push({name:'peer-1',device_id:'target',label:'Office',workdir:'/project'});
            apiFetch = async url => ({ok:true,json:async()=> url.includes('/items?') ?
              {status:'submitted',items:[{type:'assistant',text:'hello <img src=x>'}]} :
              url.includes('/devices?') ? {devices:[{name:'Office',id:'target',online:true}],choices:[]} : data});
            await openCollabModal();
            data.template = {agy:{name:'QA'}};
            $('#collab-use-template').click();
            check(collabMembers.getDraft('agy').name === 'QA','template');
            $('#collab-discover').click();
            await wait();
            check($('#collab-peers select').value==='read','new shares default to read');
            check($('#collab-peers').textContent.includes('Office'),'peer');
            check($('#collab-agent-list').textContent.includes('Office'),'member');
            $('[data-view-task="2"]').click();
            await wait();
            check($('dialog[open] article').textContent.includes('hello') && !$('dialog img'),'safe');
            check($('dialog').classList.contains('collab-split') === (innerWidth >= 1120),'split');
            check($('dialog [data-enter]').hidden,'no remote navigation');
            $('dialog [data-back]').click();
            await wait();
            check(!document.querySelector('dialog') && state.currentSessionId==='root','back');
            await openCollabModal();
            $('[data-view-task="0"]').click();
            await wait();
            check(!document.querySelector('dialog') && destination==='agy/s0','local session opens directly');
            let historyUrl='';
            apiFetch = async url => {historyUrl=url;return {ok:true,json:async()=>({status:'completed',items:[]})}};
            openCollaborationChild({parent_profile:'lead',parent_id:'other'},links[0]);
            await wait();
            check(historyUrl.includes('profile=lead') && historyUrl.includes('session_id=other'),'folder owner');
            $('dialog [data-back]').click();
            await wait();
            check(state.currentSessionId==='root','preserve current session');
            openCollaborationChild({}, {profile:'agy2',session_id:'local2'});
            check(destination==='agy2/local2','folder local');
            document.body.dataset.result='pass';
          } catch(e){document.body.dataset.error=e.message}
        });
        </script>"""
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "preview.html"
            file.write_text(html)
            for width in (375, 1280):
                result = subprocess.run([browser(), "--headless", "--use-mock-keychain", f"--window-size={width},800", "--disable-gpu", "--no-first-run",
                                     "--user-data-dir=" + directory, "--virtual-time-budget=800",
                                     "--dump-dom", file.as_uri()], capture_output=True, text=True,
                                    check=True, timeout=20)
                body = result.stdout.split("<body", 1)[-1].split(">", 1)[0]
                self.assertIn('data-result="pass"', body)
