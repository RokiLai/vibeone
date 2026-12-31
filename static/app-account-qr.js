// QR code login UI (unauthenticated browser shows QR; signed-in phone scans & approves).
(function initAccountQr(global) {
  if (typeof document === 'undefined' || document.body?.dataset?.vibeoneRelay !== '1') return;

  let pollTimer = null;
  let activeRun = 0;

  function stopPolling() {
    activeRun += 1;
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  async function postJson(url, body) {
    const res = await window.fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'qr_failed');
    return data;
  }

  function mountQrLoginTrigger(card, t, onSuccess) {
    stopPolling();
    const wrap = document.createElement('div');
    wrap.className = 'space-y-2 pt-1';
    wrap.dataset.qrLoginWrap = '1';

    const toggleBtn = document.createElement('button');
    toggleBtn.type = 'button';
    toggleBtn.className = 'vap-btn vap-btn-secondary';
    toggleBtn.style.width = '100%';
    toggleBtn.dataset.role = 'qr-login-btn';
    toggleBtn.textContent = t('用已登录手机扫码登录');

    const box = document.createElement('div');
    box.className = 'hidden vap-account-card';
    box.style.alignItems = 'center';

    async function startFlow() {
      stopPolling();
      const runId = activeRun;
      box.classList.remove('hidden');
      box.innerHTML = `<div class="vap-hint">${t('正在生成二维码...')}</div>`;
      try {
        const started = await postJson('/relay/v2/account/qr/start', {});
        if (runId !== activeRun) return;
        box.replaceChildren();
        const hint = document.createElement('p');
        hint.className = 'vap-hint';
        hint.style.textAlign = 'center';
        hint.textContent = t('在已登录手机的「设置 → Relay 账号中心」中点击「扫码登录其他设备」扫描下方二维码。');
        box.appendChild(hint);
        if (started.svg) {
          const img = document.createElement('img');
          img.width = 200;
          img.height = 200;
          img.alt = t('扫码登录二维码');
          img.style.borderRadius = '10px';
          img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(started.svg);
          box.appendChild(img);
        }
        const status = document.createElement('div');
        status.className = 'vap-session-meta';
        status.textContent = t('等待手机扫码确认...');
        box.appendChild(status);

        const row = document.createElement('div');
        row.className = 'vap-badge-row';
        const refBtn = document.createElement('button');
        refBtn.type = 'button';
        refBtn.className = 'vap-btn vap-btn-secondary';
        refBtn.textContent = t('刷新二维码');
        refBtn.onclick = startFlow;
        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'vap-btn vap-btn-secondary';
        closeBtn.textContent = t('收起');
        closeBtn.onclick = () => { stopPolling(); box.classList.add('hidden'); };
        row.append(refBtn, closeBtn);
        box.appendChild(row);

        const poll = async () => {
          if (runId !== activeRun) return;
          try {
            const res = await postJson('/relay/v2/account/qr/poll', {
              qr_id: started.qr_id,
              poll_secret: started.poll_secret,
            });
            if (runId !== activeRun) return;
            if (res.status === 'approved') {
              stopPolling();
              onSuccess(res);
              return;
            }
            if (res.status === 'expired') {
              status.textContent = t('二维码已过期，请点击刷新。');
              return;
            }
          } catch (_) {
            if (runId !== activeRun) return;
          }
          pollTimer = setTimeout(poll, 2000);
        };
        pollTimer = setTimeout(poll, 2000);
      } catch (_) {
        if (runId !== activeRun) return;
        box.innerHTML = `<div class="vap-banner vap-banner-error">${t('生成二维码失败，请稍后重试')}</div>`;
      }
    }

    toggleBtn.onclick = () => {
      if (box.classList.contains('hidden')) startFlow();
      else { stopPolling(); box.classList.add('hidden'); }
    };
    wrap.append(toggleBtn, box);
    card.appendChild(wrap);
  }

  function mountQrApproveButton(infoCard, t, onNotice, onError) {
    if (typeof VibeQrScanner === 'undefined' || !VibeQrScanner.scanAccountLogin) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'vap-btn vap-btn-secondary';
    btn.dataset.role = 'qr-approve-btn';
    btn.textContent = t('扫码登录其他设备');
    btn.onclick = () => {
      VibeQrScanner.scanAccountLogin(async (qrId) => {
        if (!window.confirm(t('确认允许该设备登录当前账号？'))) return;
        try {
          await postJson('/relay/v2/account/qr/approve', { qr_id: qrId });
          onNotice(t('已授权新设备登录'));
        } catch (_) {
          onError(t('二维码已过期或无效，请在目标设备刷新后重试'));
        }
      }, t);
    };
    infoCard.appendChild(btn);
  }

  function mountSidebarScanButton() {
    const refreshBtn = document.getElementById('btn-sidebar-refresh');
    if (!refreshBtn || document.getElementById('btn-sidebar-qr-scan')) return;
    const t = (zh) => (document.documentElement.lang === 'en'
      ? (global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN?.[zh] || global.__VIBEONE_ZH_TO_EN?.[zh] || zh)
      : zh);
    const btn = document.createElement('button');
    btn.id = 'btn-sidebar-qr-scan';
    btn.type = 'button';
    btn.className = 'p-1.5 rounded-lg hover:bg-card text-slate-400 hover:text-slate-200 active:scale-95';
    btn.title = t('扫一扫');
    btn.innerHTML = '<svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M3.75 4.875c0-.621.504-1.125 1.125-1.125h4.5c.621 0 1.125.504 1.125 1.125v4.5c0 .621-.504 1.125-1.125 1.125h-4.5A1.125 1.125 0 013.75 9.375v-4.5zM3.75 14.625c0-.621.504-1.125 1.125-1.125h4.5c.621 0 1.125.504 1.125 1.125v4.5c0 .621-.504 1.125-1.125 1.125h-4.5a1.125 1.125 0 01-1.125-1.125v-4.5zM13.5 4.875c0-.621.504-1.125 1.125-1.125h4.5c.621 0 1.125.504 1.125 1.125v4.5c0 .621-.504 1.125-1.125 1.125h-4.5A1.125 1.125 0 0113.5 9.375v-4.5z"/><path stroke-linecap="round" stroke-linejoin="round" d="M13.5 14.625h2.25v2.25h-2.25v-2.25zm4.5 0h1.125v4.5h-4.5v-1.125"/></svg>';
    btn.addEventListener('click', () => {
      if (typeof VibeQrScanner === 'undefined' || !VibeQrScanner.scanAny) return;
      if (typeof closeSidebar === 'function') closeSidebar();
      VibeQrScanner.scanAny({
        onAccountLogin: async (qrId) => {
          if (!window.confirm(t('确认允许该设备登录当前账号？'))) return;
          try {
            await postJson('/relay/v2/account/qr/approve', { qr_id: qrId });
            if (typeof showToast === 'function') showToast(t('已授权新设备登录'));
          } catch (_) {
            if (typeof showToast === 'function') showToast(t('二维码已过期或无效，请在目标设备刷新后重试'), true);
          }
        },
        onDeviceBind: async (code) => {
          try {
            const api = global.createDevicesApi?.();
            if (!api) throw new Error('unavailable');
            const preview = await api.previewBind(code);
            const name = preview?.name || preview?.host_id || '';
            if (!window.confirm(`${t('确认绑定这台电脑？')}${name ? ` (${name})` : ''}`)) return;
            await api.claimBind(code);
            if (typeof showToast === 'function') showToast(t('设备已绑定'));
            global.VibeSidebarWorkspaces?.refresh?.();
          } catch (_) {
            if (typeof showToast === 'function') showToast(t('绑定失败，请确认授权码未过期后重试'), true);
          }
        },
      }, t);
    });
    refreshBtn.insertAdjacentElement('beforebegin', btn);
  }

  mountSidebarScanButton();
  global.VibeAccountQr = { mountQrLoginTrigger, mountQrApproveButton, mountSidebarScanButton, stopPolling };
})(window);
