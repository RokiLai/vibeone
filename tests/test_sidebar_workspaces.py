"""Browser tests for unified hierarchical Device -> Account dropdown (with standalone Cloud Muse)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser


class SidebarWorkspacesTests(unittest.TestCase):
    def test_unified_dropdown_hierarchy_and_standalone_muse(self):
        scripts = "\n".join(
            (ROOT / "static" / f).read_text(encoding="utf-8")
            for f in ("app-unread.js", "app-sidebar-workspaces.js", "app-profile-display.js", "app-profiles.js")
        )
        html = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><body data-vibeone-relay="1">
        <button id="btn-sidebar-open" type="button"></button>
        <div id="sidebar-profile-section">
          <button id="btn-profile-toggle" type="button">
            <span class="w-1.5 h-1.5 rounded-full"></span>
            <span id="profile-current-label"></span>
            <span></span>
          </button>
          <div id="profile-list"></div>
        </div>
        <div id="sidebar-actions-section">
          <div class="grid grid-cols-2"><button id="btn-sidebar-new-general"></button><button id="btn-sidebar-new"></button></div>
        </div>
        <button id="btn-sidebar-refresh"></button>
        <script>
        const $ = id => document.getElementById(id);
        const escapeHtml = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
        const state = {
          currentProfile: 'agy2',
          currentProfileEmail: 'a@example.com',
          unreadTotal: 1,
          unreadByProfile: { codex: 1 },
          profiles: [
            { name: 'agy2', backend: 'agy', email: 'a@example.com', logged_in: true, is_current: true, warm: true },
            { name: 'codex', backend: 'codex', email: 'c@example.com', logged_in: true, is_current: false, warm: true },
            { name: 'muse', backend: 'muse', email: 'legacy', logged_in: true, is_current: false, warm: true },
          ],
        };
        const opened = [];
        window.VibeAccountWorkspace = {
          cloud: false,
          credential: { bindingId: 'b1', deviceId: 'h1' },
          switchDevice: (bid, prof) => opened.push(['dev', bid, prof || '']),
          switchToMuse: () => opened.push(['muse']),
        };
        window.createDevicesApi = () => ({
          list: async () => ({
            devices: [
              { binding_id: 'b1', host_id: 'h1', name: 'Mac mini', online: true, status: 'active' },
              { binding_id: 'b2', host_id: 'h2', name: 'mbp', online: true, status: 'active' },
              { binding_id: 'b3', host_id: 'h3', name: 'Office', online: false, status: 'active' },
            ],
          }),
        });
        window.VibeRelayProfiles = {
          fetchDeviceProfiles: async () => [
            { name: 'codex', backend: 'codex', email: 'mbp@example.com', logged_in: true, unread_count: 3, busy_count: 1 },
            { name: 'muse', backend: 'muse', email: 'should-not-appear', logged_in: true, unread_count: 9 },
          ],
        };
        window.VibeRelayMuse = { accountStatus: async () => ({ authenticated: true, enabled: true }) };
        </script><script>""" + scripts + """</script><script>
        window.addEventListener('load', async () => {
          try {
            await window.VibeSidebarWorkspaces.refresh();
            if ($('profile-current-label').textContent !== 'Mac mini / a@example.com') throw Error('bad_header:' + $('profile-current-label').textContent);
            const list = $('profile-list');
            const groups = Array.from(list.querySelectorAll('[data-device-group]')).map(g => g.dataset.deviceGroup);
            if (groups.join(',') !== 'b1,b2,b3,muse') throw Error('groups:' + groups.join(','));
            // Muse MUST NOT appear under any computer group (b1 or b2)
            if (list.querySelector('[data-device-group="b1"]').textContent.toLowerCase().includes('muse')) throw Error('muse_in_b1');
            if (list.querySelector('[data-device-group="b2"]').textContent.toLowerCase().includes('muse')) throw Error('muse_in_b2');
            // Cross-device unread aggregation (local 1 + mbp codex 3 = 4, ignoring muse 9)
            if (window.VibeSidebarWorkspaces.getRemoteUnreadTotal() !== 3) throw Error('remote_unread');
            if ($('profile-toggle-unread-badge').textContent !== '4') throw Error('toggle_badge:' + $('profile-toggle-unread-badge').textContent);
            if ($('sidebar-open-unread-badge').textContent !== '4') throw Error('open_badge:' + $('sidebar-open-unread-badge').textContent);
            if (!list.querySelector('[data-device-group="b2"]').textContent.includes('1 运行中')) throw Error('remote_busy_missing');
            // Real-time SSE summary and offline presence events
            window.VibeSidebarWorkspaces.applyEventMessage({ type: 'device_summary', device_id: 'h2', unread: 5, busy: 2 });
            if (window.VibeSidebarWorkspaces.getRemoteUnreadTotal() !== 5) throw Error('sse_summary_unread');
            if ($('profile-toggle-unread-badge').textContent !== '6') throw Error('sse_toggle_badge');
            window.VibeSidebarWorkspaces.applyEventMessage({ type: 'device_presence', device_id: 'h2', online: false });
            if (window.VibeSidebarWorkspaces.getRemoteUnreadTotal() !== 0) throw Error('sse_offline_clears_unread');
            if (!list.querySelector('[data-device-group="b2"]').textContent.includes('离线')) throw Error('sse_offline_label');
            window.VibeSidebarWorkspaces.applyEventMessage({ type: 'device_presence', device_id: 'h2', online: true });
            await window.VibeSidebarWorkspaces.refresh();
            // Click remote account codex under mbp (b2)
            list.querySelector('[data-remote-binding="b2"][data-remote-profile="codex"]').click();
            // Click standalone Cloud Muse
            list.querySelector('[data-remote-muse="1"]').click();
            if (JSON.stringify(opened) !== JSON.stringify([['dev','b2','codex'], ['muse']])) {
              throw Error('opened:' + JSON.stringify(opened));
            }
            // In Cloud Muse mode: dropdown stays visible (showing Cloud Muse), dir picker hidden
            window.VibeAccountWorkspace.cloud = true;
            renderProfileHeader();
            if ($('profile-current-label').textContent !== '云端 Muse') throw Error('muse_header');
            if ($('sidebar-profile-section').classList.contains('hidden')) throw Error('dropdown_should_stay_visible');
            if (!$('btn-sidebar-new').classList.contains('hidden')) throw Error('dir_should_hide_in_muse');
            document.body.dataset.result = 'pass';
          } catch (e) {
            document.body.dataset.error = e.message;
          }
        });
        </script></body></html>"""
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "ws.html"
            page.write_text(html, encoding="utf-8")
            res = subprocess.run([
                browser(), "--headless", "--use-mock-keychain", "--disable-gpu",
                "--user-data-dir=" + tmp, "--no-first-run", "--virtual-time-budget=1200",
                "--dump-dom", page.as_uri(),
            ], text=True, capture_output=True, timeout=20, check=True)
            body = res.stdout.split("<body", 1)[1].split(">", 1)[0]
            self.assertIn('data-result="pass"', body, body)
