"""Browser verification for Work Devices API and Panel (P2C)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_collaboration_links import ROOT, browser

SCRIPTS = ("app-i18n-dict-account-panel.js", "app-i18n-dict-devices.js", "app-devices-api.js", "app-devices-panel.js")

CHECKS = r"""
<script>
function check(v, msg) { if (!v) throw new Error(msg); }
const wait = () => new Promise(r => setTimeout(r, 20));
window.addEventListener('load', async () => {
  try {
    check(window.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN['多设备账号'] === 'Multi-Device Account', 'account dict preserved');
    check(window.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN['工作设备'] === 'Work Devices', 'devices dict merged into frozen account dict');
    let devices = [
      { binding_id: 'b1', host_id: 'h1', name: 'MacBook Pro', platform: 'darwin', status: 'active', online: true, client_trusted: true, agents_summary: [{id:'codex'}] },
      { binding_id: 'b2', host_id: 'h2', name: 'Mac mini', platform: 'darwin', status: 'active', online: false, client_trusted: false, agents_summary: [] },
    ];
    const mockFetch = async (url, opts) => {
      const body = opts && opts.body ? JSON.parse(opts.body) : {};
      if (url === '/relay/v2/devices') return { ok: true, status: 200, json: async () => ({ devices }) };
      if (url === '/relay/v2/devices/bind/preview') {
        if (body.code === 'BAD') return { ok: false, status: 404, json: async () => ({ detail: 'not_found' }) };
        return { ok: true, status: 200, json: async () => ({ host_id: 'h3', name: 'Linux Box', platform: 'linux', agents_summary: [{id:'agy'}] }) };
      }
      if (url === '/relay/v2/devices/bind/claim') {
        const added = { binding_id: 'b3', host_id: 'h3', name: 'Linux Box', platform: 'linux', status: 'active', online: true, client_trusted: true, agents_summary: [{id:'agy'}] };
        devices = [added, ...devices];
        return { ok: true, status: 200, json: async () => ({ device: added }) };
      }
      if (url === '/relay/v2/devices/b1/rename') {
        devices = devices.map(d => d.binding_id === 'b1' ? Object.assign({}, d, { name: body.name }) : d);
        return { ok: true, status: 200, json: async () => ({ device: devices.find(d => d.binding_id === 'b1') }) };
      }
      if (url === '/relay/v2/devices/b2/unbind') {
        devices = devices.filter(d => d.binding_id !== 'b2');
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      return { ok: false, status: 404, json: async () => ({ detail: 'not_found' }) };
    };
    const api = createDevicesApi(mockFetch);
    const root = document.getElementById('root');
    const cleanup = mountDevicesSection(root, api, 'zh', '-current');
    await wait();
    check(root.querySelectorAll('[data-device-id]').length === 2, 'initial 2 devices');
    check(!root.textContent.includes('未授权此控制端'), 'per-client untrusted badge removed');
    check(!root.textContent.includes('trust --'), 'per-client trust command removed');
    // Add device flow
    root.querySelector('[data-devices-toggle-add]').click();
    check(root.textContent.includes('http://127.0.0.1:8766'), 'gui binding hint shown');
    check(!root.textContent.includes('python -m vibeone.device_binding'), 'cli hint removed');
    const inp = root.querySelector('[data-devices-code-input]');
    inp.value = 'ABCD-EFGH-2345';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    root.querySelector('[data-devices-preview]').click();
    await wait();
    check(root.textContent.includes('Linux Box'), 'preview shown');
    root.querySelector('[data-devices-claim]').click();
    await wait();
    check(root.querySelectorAll('[data-device-id]').length === 3, 'device added');

    // Rename device
    root.querySelector('[data-device-rename="b1"]').click();
    const rinp = root.querySelector('[data-device-rename-input="b1"]');
    rinp.value = 'Office MacBook';
    rinp.dispatchEvent(new Event('input', { bubbles: true }));
    root.querySelector('[data-device-rename-save="b1"]').click();
    await wait();
    check(root.textContent.includes('Office MacBook'), 'renamed');

    // Unbind device (two-step confirm)
    root.querySelector('[data-device-unbind="b2"]').click();
    root.querySelector('[data-device-unbind-confirm="b2"]').click();
    await wait();
    check(root.querySelectorAll('[data-device-id]').length === 2, 'unbound');

    // English translation check
    cleanup();
    const cleanupEn = mountDevicesSection(root, api, 'en');
    await wait();
    check(root.textContent.includes('Work Devices') && root.textContent.includes('Add Device'), 'en i18n');
    cleanupEn();
    const pending = { ...devices[0], binding_id: 'pending', host_id: 'h3', status: 'pending_verify', client_trusted: false };
    let claims = 0;
    const verifyCleanup = mountDevicesSection(root, {
      list: async () => ({devices:[pending]}),
      previewBind: async code => ({host_id:code === 'MATCH' ? 'h3' : 'elsewhere',name:'Target'}),
      claimBind: async code => { check(code === 'MATCH','wrong code'); claims++; },
    }, 'en');
    await wait();
    root.querySelector('[data-device-verify]').click();
    check(root.querySelector('[data-devices-add-box]').textContent.includes('h3'), 'selected host ID');
    const preview = async code => {
      const field = root.querySelector('[data-devices-code-input]');
      field.value = code;
      field.dispatchEvent(new Event('input'));
      root.querySelector('[data-devices-preview]').click();
      await wait();
    };
    await preview('OTHER');
    check(!root.querySelector('[data-devices-claim]') && !claims && root.textContent.includes('different device'), 'reject wrong host');
    await preview('MATCH');
    check(!claims, 'explicit confirmation required');
    root.querySelector('[data-devices-claim]').click();
    await wait();
    check(claims === 1 && !root.querySelector('[data-devices-add-box]'), 'verified host claimed');
    verifyCleanup();
    document.body.dataset.result = 'pass';
  } catch (e) {
    document.body.dataset.error = e.message;
  }
});
</script>
"""


def page():
    scripts = "\n".join((ROOT / "static" / n).read_text(encoding="utf-8") for n in SCRIPTS)
    return '<!doctype html><meta charset="utf-8"><div id="root"></div><script>' + scripts + "</script>" + CHECKS


class DevicesPanelTests(unittest.TestCase):
    def test_devices_panel_flow(self):
        with tempfile.TemporaryDirectory() as d:
            html = Path(d) / "test.html"
            html.write_text(page(), encoding="utf-8")
            out = subprocess.run([
                browser(), "--headless", "--use-mock-keychain", "--disable-gpu", "--user-data-dir=" + d,
                "--no-first-run", "--virtual-time-budget=500", "--window-size=900,720",
                "--dump-dom", html.as_uri()], capture_output=True, text=True, timeout=30, check=True)
            body = out.stdout.split("<body", 1)[-1].split(">", 1)[0]
            self.assertIn('data-result="pass"', body, body)


if __name__ == "__main__":
    unittest.main()
