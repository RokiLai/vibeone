// The account cookie stays HttpOnly. Each tab keeps only its selected binding ID.
(function (global) {
  if (document.body.dataset.vibeoneRelay !== '1') return;
  const storageKey = 'vibeone_account_target_v2';
  let credential = null;
  let chosen = '';
  let automatic = false;
  let cloud = false;
  let unavailable = false;
  let currentLogin = '';
  let opening = false;
  let openPanel;
  let closePanel;
  const eligible = d => d.status === 'active' && d.online && d.client_trusted;
  function remember(id) {
    chosen = id;
    try { sessionStorage.setItem(storageKey, id); } catch (_) {}
  }

  function leave(binding) {
    if (binding && binding !== credential?.bindingId && binding !== chosen) return;
    remember('picker');
    automatic = false;
    if (credential || cloud || unavailable) {
      state.manualClose = true;
      state.ws?.close();
      VibeRelay.disconnect();
      location.reload();
    }
  }

  async function connect(device, api, cancelled) {
    if (opening || !eligible(device)) return;
    opening = true;
    automatic = false;
    try {
      const grant = await api.authorize(device.binding_id);
      if (!grant.ok || grant.binding_id !== device.binding_id || grant.host_id !== device.host_id) {
        throw new Error('Device authorization mismatch');
      }
      if (cancelled()) return;
      if (state.booted || credential || unavailable) {
        remember(device.binding_id);
        location.reload();
        return;
      }
      const pair = await VibeCrypto.generateKeypair();
      if (cancelled()) return;
      VibeRelay.disconnect();
      credential = { bindingId: device.binding_id, deviceId: device.host_id,
        relayUrl: location.origin, publicKeyB64: pair.publicKeyB64, privateJwk: pair.privateJwk };
      VibeTransport.useAccountHost(device.host_id);
      await VibeRelay.connectAccount();
      if (cancelled()) throw new Error('Account view closed');
      await checkAuthAndBoot();
      if (!state.booted) throw new Error('Workspace unavailable');
      remember(device.binding_id);
      VibeRelayUi.renderModeBadge();
      closePanel();
    } catch (error) {
      if (credential && !state.booted) {
        VibeRelay.disconnect();
        credential = null;
        VibeTransport.useAccountHost('');
      }
      throw error;
    } finally {
      opening = false;
    }
  }

  function choose(devices) {
    if (!automatic || state.booted || opening) return;
    automatic = false;
    const candidates = devices.filter(eligible);
    if (chosen) return candidates.find(d => d.binding_id === chosen);
    if (candidates.length === 1) return candidates[0];
  }

  async function land(devices, sessionId, cancelled) {
    if (!automatic || state.booted || opening) return;
    if (unavailable) { automatic = false; location.reload(); return; }
    currentLogin = sessionId;
    const device = choose(devices);
    if (device) return device;
    if (typeof VibeRelayMuse === 'undefined' || !VibeRelayMuse.accountStatus) return;
    const status = await VibeRelayMuse.accountStatus();
    if (cancelled() || opening || state.booted) return;
    if (!status.enabled) {
      if (!devices.some(eligible)) showUnavailable(devices);
      return;
    }
    cloud = true;
    VibeRelay.disconnect();
    VibeRelayMuse.useAccount(status);
    state.currentProfile = 'muse';
    state.currentSessionId = '';
    state.manualClose = false;
    hideOfflineOverlay();
    els.authOverlay.classList.add('hidden');
    state.booted = true;
    statusBadge();
    connectWs();
    closePanel();
  }

  function statusBadge() {
    const badge = document.getElementById('relay-mode-badge');
    if (badge) badge.textContent = 'Muse';
  }

  function showUnavailable(devices) {
    const empty = document.getElementById('empty-state');
    if (!empty) return;
    const en = document.documentElement.lang === 'en';
    const label = zh => en ? global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN[zh] : zh;
    const text = document.createElement('p');
    text.textContent = label(devices.length ? '暂无可连接的电脑，请检查设备是否在线并已授权。' : '添加工作设备后即可开始聊天。');
    const button = document.createElement('button');
    button.className = 'rounded-xl bg-blue-600 px-4 py-2 text-white';
    button.textContent = label('管理工作设备');
    button.onclick = openPanel;
    unavailable = true;
    empty.replaceChildren(text, button);
    if (typeof openSettingsModal === 'function') {
      const setup = document.createElement('button');
      setup.className = button.className;
      setup.textContent = label('设置 Muse');
      setup.onclick = () => openSettingsModal('muse');
      empty.append(setup);
    }
    document.querySelector('#composer-card').inert = true;
    state.manualClose = true;
    hideOfflineOverlay();
    closePanel();
  }

  async function logout() {
    const api = global.createPasskeyAccountApi();
    try {
      const current = (await api.me()).sessions.find(s => s.current);
      if (current && current.session_id === currentLogin) await api.revoke(currentLogin);
    } catch (err) {
      if (err.code !== 'unauthorized') { openPanel(); return; }
    }
    leave();
  }

  async function restore() {
    try { chosen = sessionStorage.getItem(storageKey) || ''; } catch (_) {}
    if (typeof VibeRelay !== 'undefined' && VibeRelay.purgeLegacyCredentials) {
      VibeRelay.purgeLegacyCredentials();
    }
    const en = document.documentElement.lang === 'en';
    showOfflineOverlay(en ? global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN['登录账号或连接工作设备。'] : '登录账号或连接工作设备。');
    document.querySelector('#offline-overlay h1').textContent = 'VibeOne Relay';
    try {
      const account = await global.createPasskeyAccountApi().me();
      currentLogin = account.sessions?.find(session => session.current)?.session_id || '';
      automatic = chosen !== 'picker';
      if (automatic && typeof global.createDevicesApi === 'function') {
        try {
          const devicesApi = global.createDevicesApi();
          const res = await devicesApi.list();
          const list = Array.isArray(res && res.devices) ? res.devices : [];
          const selected = await land(list, currentLogin, () => false);
          if (selected) {
            await connect(selected, devicesApi, () => false);
            if (state.booted) return true;
          }
          if (state.booted || unavailable) return true;
        } catch (_) {}
      }
      openPanel();
    } catch (err) {
      if (chosen) openPanel();
    }
    return true;
  }

  global.VibeAccountWorkspace = {
    get cloud() { return cloud; },
    get signedIn() { return Boolean(currentLogin || credential || cloud || unavailable); },
    openMuse() { remember('muse'); location.reload(); },
    get credential() { return credential; },
    install(open, close) { openPanel = open; closePanel = close; },
    signedIn() { remember(''); automatic = !state.booted; },
    enter() { automatic = !state.booted && chosen !== 'picker'; },
    choose, land, connect, leave, restore, logout,
    closed(code) {
      if (code === 4003 && state.booted && credential) leave();
    },
  };
})(window);
