// Only the staged Relay PWA carries this flag. Direct Host pages do no account I/O.
(function initRelayAccountEntry() {
  if (document.body.dataset.vibeoneRelay !== '1') return;
  const labels = {
    'Relay 账号登录 / 注册': 'Sign in or register a Relay account',
    '选择工作设备': 'Choose a work device',
    '已登录，请选择或验证工作设备。': 'Signed in. Choose or verify a work device.',
    'Relay 账号中心': 'Relay account center',
    '登录 Relay 账号以使用 Muse 或连接工作设备。': 'Sign in to Relay to use Muse or connect to a work device.',
  };
  Object.assign(window.__VIBEONE_ZH_TO_EN, labels);
  const en = () => document.documentElement.lang === 'en';
  const text = zh => en() ? labels[zh] : zh;
  const overlay = document.getElementById('offline-overlay');
  const retry = document.getElementById('btn-offline-retry');
  const detail = document.getElementById('offline-detail');
  const settings = document.getElementById('btn-settings-security');
  const dialog = document.createElement('dialog');
  dialog.id = 'relay-account-dialog';
  dialog.dataset.i18nSkip = '1';
  dialog.style.cssText = 'margin:auto;width:min(440px,94vw);max-height:90dvh;overflow:auto;' +
    'padding:0;border:0;border-radius:16px;background:#111723;color:#fff;overscroll-behavior:contain;' +
    '-webkit-overflow-scrolling:touch';
  if (!document.getElementById('relay-account-dialog-style')) {
    const dlgStyle = document.createElement('style');
    dlgStyle.id = 'relay-account-dialog-style';
    dlgStyle.textContent = '#relay-account-dialog::backdrop{background:rgba(0,0,0,.72);backdrop-filter:blur(3px)}' +
      '#relay-account-dialog[data-kb-open="1"]{margin:0 auto;left:0;right:0;bottom:auto}';
    (document.head || document.documentElement).append(dlgStyle);
  }
  const panel = document.createElement('div');
  dialog.append(panel);
  document.body.append(dialog);
  let cleanup;
  function syncDialogViewport() {
    if (!dialog.open) return;
    const vv = window.visualViewport;
    const vh = vv ? vv.height : window.innerHeight;
    const offsetTop = vv ? vv.offsetTop : 0;
    const kbOpen = Boolean(vv && vv.height < window.innerHeight - 100);
    if (kbOpen) {
      dialog.dataset.kbOpen = '1';
      dialog.style.position = 'fixed';
      dialog.style.top = `${Math.max(8, Math.round(offsetTop + 8))}px`;
      dialog.style.bottom = 'auto';
      dialog.style.margin = '0 auto';
      dialog.style.maxHeight = `${Math.max(200, Math.floor(vh - 16))}px`;
      panel.style.paddingBottom = '24px';
    } else {
      delete dialog.dataset.kbOpen;
      dialog.style.position = '';
      dialog.style.top = '';
      dialog.style.bottom = '';
      dialog.style.margin = 'auto';
      dialog.style.maxHeight = `${Math.max(260, Math.floor(vh * 0.9))}px`;
      panel.style.paddingBottom = '';
    }
  }
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', syncDialogViewport);
    window.visualViewport.addEventListener('scroll', syncDialogViewport);
  }
  window.addEventListener('resize', syncDialogViewport);
  dialog.addEventListener('focusin', event => {
    const target = event.target;
    if (!target || !/^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
    const bringIntoView = () => {
      syncDialogViewport();
      if (dialog.open && typeof target.scrollIntoView === 'function') {
        target.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    };
    setTimeout(bringIntoView, 120);
    setTimeout(bringIntoView, 320);
  });
  function closePanel() {
    if (panel.querySelector('[data-role="recovery-code-value"], [data-role="submit-btn"]:disabled')) return;
    if (overlay && !overlay.classList.contains('hidden') && detail) {
      const signedIn = Boolean(panel.querySelector('[data-view="account"]'));
      const entry = overlay.querySelector('[data-relay-account]');
      if (entry) entry.textContent = text(signedIn ? '选择工作设备' : 'Relay 账号登录 / 注册');
      detail.textContent = text(signedIn ? '已登录，请选择或验证工作设备。' : '登录 Relay 账号以使用 Muse 或连接工作设备。');
    }
    dialog.close();
  }
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    closePanel();
  });
  dialog.addEventListener('close', () => {
    if (cleanup) cleanup();
    cleanup = null;
    panel.replaceChildren();
    delete dialog.dataset.kbOpen;
  });
  function openPanel() {
    if (dialog.open) return;
    dialog.setAttribute('aria-label', text('Relay 账号中心'));
    dialog.showModal();
    cleanup = window.mountAccountPanel(panel, window.createPasskeyAccountApi(), en() ? 'en' : 'zh', closePanel);
    syncDialogViewport();
  }
  function addEntry(anchor, label, before) {
    if (!anchor) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.relayAccount = '1';
    button.className = 'w-full px-3 py-2 rounded-xl border border-border text-sm font-medium text-white ' +
      (before ? 'bg-blue-600 hover:bg-blue-500' : 'bg-bg hover:bg-card');
    button.textContent = label;
    button.addEventListener('click', () => {
      if (before) window.VibeAccountWorkspace?.enter();
      openPanel();
    });
    anchor.insertAdjacentElement(before ? 'beforebegin' : 'afterend', button);
  }
  window.VibeAccountWorkspace?.install(openPanel, closePanel);
  addEntry(retry, 'Relay 账号登录 / 注册', true);
  addEntry(settings, 'Relay 账号中心', false);

  // An unpaired Relay shell has no Host /api/auth/check endpoint.
  if (!overlay || !retry) return;
  overlay.firstElementChild.style.cssText += ';max-height:92dvh;overflow-y:auto';
  const title = overlay.querySelector('h1');
  const original = title.textContent;
  async function refreshWelcome() {
    if (overlay.classList.contains('hidden') || !detail.textContent.includes('404')) return;
    if (typeof VibeRelay !== 'undefined' && VibeRelay.loadCredentials()) return;
    try {
      const response = await window.fetch('/relay/health', {cache:'no-store'});
      if (!response.ok || !(await response.json()).ok || !detail.textContent.includes('404')) return;
      title.textContent = 'VibeOne Relay';
      detail.textContent = text('登录 Relay 账号以使用 Muse 或连接工作设备。');
    } catch (_) { /* Keep the connection error on network failure. */ }
  }
  retry.addEventListener('click', () => { title.textContent = original; });
  new MutationObserver(refreshWelcome).observe(detail, {childList:true, characterData:true, subtree:true});
  refreshWelcome();
})();
