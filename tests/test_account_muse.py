"""Phone account login with no authorized work computer."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_account_workspace import PAGE, ROOT, SCRIPTS, browser

CHECK = """
<div id="empty-state"></div><div id="composer-card"></div>
<script>
devices=['one','two'].map(binding_id=>({...base,binding_id,status:'pending_verify'}));
const els={authOverlay:document.createElement('div')};
function hideOfflineOverlay(){}
function connectWs(){calls.push('chat')}
VibeTransport.useAccountMuse=()=>calls.push('muse');
VibeTransport.getConfig=()=>({relayUrl:'https://example.test'});
function createTransportWebSocket(url){return Object.assign(new EventTarget(),{url})}
const context='c'.repeat(64);
window.fetch=async (url,init)=>{
  if(url==='/relay/muse/account/status')return Response.json({authenticated:true,enabled,context});
  if(!url.pathname.endsWith('/'+context+'/sessions') || init.headers.has('Authorization'))throw Error('scope');
  return Response.json({ok:true});
};
function check(value,message){if(!value)throw Error(message)}
window.addEventListener('load',async()=>{
 try{
  const el=sel=>document.querySelector(sel),role=name=>el('[data-role="'+name+'"]');
  const wait=()=>new Promise(r=>setTimeout(r,40));
  await VibeAccountWorkspace.restore();
  el('[data-relay-account]').click();await wait();
  role('email-input').value=account.email;
  role('email-input').dispatchEvent(new Event('input'));
  role('submit-btn').click();await wait();
  check(!el('dialog[open]'),'panel');
  if(enabled){
    check(state.booted && state.currentProfile==='muse' && calls.join(',')==='muse,chat','landing');
    check(!VibeRelayMuse.loadToken(),'legacy');
    const res=await VibeRelayMuse.fetch('/api/sessions',{headers:{Authorization:'old'}});
    check((await res.json()).ok,'history');
    check((await VibeRelayMuse.fetch('/api/host')).status===404,'host');
    const ws=VibeRelayMuse.openSocket('/ws?session=test&token=old');
    check(ws.url.endsWith('/'+context+'/ws?session_id=test'),'session');
    check(VibeRelayMuse.resolveAssetUrl('/relay/muse/uploads/test.png?token=old').endsWith('/'+context+'/uploads/test.png'),'asset');
  }else{
    check(!state.booted && !calls.length && el('#composer-card').inert,'disabled');
    check(el('#empty-state button').textContent,'manage');
  }
  document.body.dataset.result='pass';
 }catch(e){document.body.dataset.error=e.message}
});
</script>"""


class AccountMuseTests(unittest.TestCase):
    def test_account_chat_without_trusted_host(self):
        scripts = '\n'.join((ROOT/'static'/f).read_text() for f in (*SCRIPTS, 'app-muse-relay.js'))
        for enabled in ('true', 'false'):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as tmp:
                page = Path(tmp)/'view.html'
                page.write_text(PAGE + f'<script>const enabled={enabled};\n' + scripts + '</script>' + CHECK)
                result = subprocess.run([browser(), '--headless', '--use-mock-keychain', '--disable-gpu',
                                         '--user-data-dir='+tmp, '--no-first-run', '--virtual-time-budget=1200',
                                         '--dump-dom', page.as_uri()], text=True, capture_output=True,
                                        timeout=20, check=True)
                body = result.stdout.split('<body', 1)[1].split('>', 1)[0]
                self.assertIn('data-result="pass"', body, body)

    def test_switch_to_muse_keeps_host_profiles(self):
        scripts = '\n'.join((ROOT/'static'/f).read_text() for f in ('app-muse-relay.js', 'app-profiles.js'))
        harness = """<!doctype html><body data-vibeone-relay="1">
        <span id="profile-current-label"></span><div id="profile-list"></div>
        <script>
        const $=id=>document.getElementById(id);
        const escapeHtml=s=>String(s??'');
        const state={currentProfile:'muse',currentProfileEmail:'',profiles:[]};
        const requests=[];
        const context='d'.repeat(64);
        window.VibeAccountWorkspace={cloud:false,credential:{bindingId:'b1',deviceId:'h1'}};
        const VibeTransport={
          getConfig:()=>({mode:'relay',relayUrl:'https://example.test',deviceId:'h1'}),
          getMode:()=>'relay',
          useAccountMuse(){},
        };
        window.fetch=async (url)=>{
          if(url==='/relay/muse/account/status')return Response.json({authenticated:true,enabled:true,context});
          throw Error('unexpected_window_fetch:'+url);
        };
        async function apiFetch(path){
          if(VibeRelayMuse.shouldHandleFetch(path))return VibeRelayMuse.fetch(path);
          requests.push(path);
          if(path.includes('profile=muse'))return new Response('forbidden',{status:403});
          return Response.json({current_profile:'agy2',profiles:[
            {name:'agy2',backend:'agy',email:'a@example.com',logged_in:true,is_current:true,warm:true},
            {name:'codex',backend:'codex',email:'c@example.com',logged_in:true,is_current:false,warm:true},
          ]});
        }
        """ + scripts + """
        window.addEventListener('load',async()=>{
          try{
            await VibeRelayMuse.checkStatus();
            await loadProfiles();
            const names=state.profiles.map(p=>p.name);
            if(requests.join(',')!=='/api/profiles')throw Error('bad_request:'+requests.join(','));
            if(names.join(',')!=='agy2,codex,muse')throw Error('bad_profiles:'+names.join(','));
            if(!state.profiles.find(p=>p.name==='muse')?.is_current)throw Error('muse_not_current');
            window.VibeAccountWorkspace.cloud=true;
            if(!VibeRelayMuse.shouldHandleFetch('/api/profiles'))throw Error('cloud_should_handle');
            document.body.dataset.result='pass';
          }catch(e){document.body.dataset.error=e.message}
        });
        </script></body>"""
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp)/'profiles.html'
            page.write_text(harness)
            result = subprocess.run([browser(), '--headless', '--use-mock-keychain', '--disable-gpu',
                                     '--user-data-dir='+tmp, '--no-first-run', '--virtual-time-budget=1200',
                                     '--dump-dom', page.as_uri()], text=True, capture_output=True,
                                    timeout=20, check=True)
            body = result.stdout.split('<body', 1)[1].split('>', 1)[0]
            self.assertIn('data-result="pass"', body, body)
