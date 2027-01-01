// Only the staged Relay PWA carries this flag. Direct Host pages do no account I/O.
(function initRelayAccountEntry() {
  if (document.body.dataset.vibeoneRelay !== '1') return;
  const labels = {
    '账号登录 / 注册': 'Sign in or register',
    '选择工作设备': 'Choose a work device',
    '已登录，请选择或验证工作设备。': 'Signed in. Choose or verify a work device.',
    '账号与设备': 'Account & Devices',
    '登录账号以使用 Muse 或连接工作设备。': 'Sign in to use Muse or connect to a work device.',
    '管理工作设备与已登录会话': 'Manage work devices & signed-in sessions',
    '登录后可管理工作设备与云端服务': 'Sign in to manage work devices & cloud services',
    '邮箱未验证': 'Email unverified',
  };
  Object.assign(window.__VIBEONE_ZH_TO_EN, labels);
  const en = () => document.documentElement.lang === 'en';
  const text = zh => en() ? labels[zh] : zh;
  const overlay = document.getElementById('offline-overlay');
  const retry = document.getElementById('btn-offline-retry');
  const detail = document.getElementById('offline-detail');
  const settings = document.getElementById('btn-settings-security');
  const cardSlot = document.getElementById('settings-account-card-slot');
  let accountCard = null;
  let accountSummary = null;
  let summarySeq = 0;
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
      if (entry) entry.textContent = text(signedIn ? '选择工作设备' : '账号登录 / 注册');
      detail.textContent = text(signedIn ? '已登录，请选择或验证工作设备。' : '登录账号以使用 Muse 或连接工作设备。');
    }
    dialog.close();
    refreshSummary();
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
    dialog.setAttribute('aria-label', text('账号与设备'));
    dialog.showModal();
    cleanup = window.mountAccountPanel(panel, window.createPasskeyAccountApi(), en() ? 'en' : 'zh', closePanel);
    syncDialogViewport();
  }
  function renderAccountCard() {
    if (!accountCard) return;
    const email = accountSummary && accountSummary.email ? String(accountSummary.email) : '';
    const unverified = Boolean(accountSummary && accountSummary.email_verified === false);
    accountCard.replaceChildren();
    const left = document.createElement('span');
    left.className = 'flex items-center gap-3 min-w-0';
    const avatar = document.createElement('span');
    avatar.className = 'w-7 h-7 rounded-full border border-border bg-card flex items-center justify-center text-[11px] font-semibold text-blue-300 shrink-0';
    avatar.textContent = email ? email[0].toUpperCase() : '•';
    const meta = document.createElement('span');
    meta.className = 'min-w-0 text-left';
    const top = document.createElement('span');
    top.className = 'flex items-center gap-1.5 min-w-0';
    const titleEl = document.createElement('span');
    titleEl.className = 'text-xs font-medium text-slate-100 truncate';
    titleEl.textContent = email || text('账号登录 / 注册');
    top.append(titleEl);
    if (email && unverified) {
      const badge = document.createElement('span');
      badge.className = 'px-1.5 py-0.5 rounded-full text-[10px] bg-amber-500/20 text-amber-300 border border-amber-500/30 shrink-0';
      badge.textContent = text('邮箱未验证');
      top.append(badge);
    }
    const sub = document.createElement('span');
    sub.className = 'block text-[11px] text-slate-400 truncate mt-0.5';
    sub.textContent = text(email ? '管理工作设备与已登录会话' : '登录后可管理工作设备与云端服务');
    meta.append(top, sub);
    left.append(avatar, meta);
    const arrow = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    arrow.setAttribute('class', 'w-3.5 h-3.5 text-slate-500 shrink-0');
    arrow.setAttribute('fill', 'none');
    arrow.setAttribute('stroke', 'currentColor');
    arrow.setAttribute('stroke-width', '2');
    arrow.setAttribute('viewBox', '0 0 24 24');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('stroke-linejoin', 'round');
    path.setAttribute('d', 'M8.25 4.5l7.5 7.5-7.5 7.5');
    arrow.append(path);
    accountCard.append(left, arrow);
  }
  async function refreshSummary() {
    if (!accountCard || typeof window.createPasskeyAccountApi !== 'function') return;
    const seq = ++summarySeq;
    let nextSummary = null;
    try {
      const api = window.createPasskeyAccountApi();
      if (!api || typeof api.me !== 'function') return;
      const data = await api.me();
      nextSummary = data && data.email ? data : null;
    } catch (_) {
      nextSummary = null;
    }
    if (seq !== summarySeq) return;
    accountSummary = nextSummary;
    renderAccountCard();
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
  window.VibeAccountEntry = { refreshSummary };
  addEntry(retry, '账号登录 / 注册', true);
  if (cardSlot) {
    accountCard = document.createElement('button');
    accountCard.type = 'button';
    accountCard.dataset.relayAccount = '1';
    accountCard.className = 'w-full px-3.5 py-3 hover:bg-card active:scale-[0.99] text-slate-200 flex items-center justify-between gap-3 transition';
    accountCard.addEventListener('click', openPanel);
    cardSlot.replaceChildren(accountCard);
    renderAccountCard();
    window.addEventListener('vibeone:langchange', renderAccountCard);
  } else {
    addEntry(settings, '账号与设备', false);
  }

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
      title.textContent = 'VibeOne';
      detail.textContent = text('登录账号以使用 Muse 或连接工作设备。');
    } catch (_) { /* Keep the connection error on network failure. */ }
  }
  retry.addEventListener('click', () => { title.textContent = original; });
  new MutationObserver(refreshWelcome).observe(detail, {childList:true, characterData:true, subtree:true});
  refreshWelcome();
})();
