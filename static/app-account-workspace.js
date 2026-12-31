// The account cookie stays HttpOnly. Each tab keeps only its selected binding ID.
(function (global) {
  if (document.body.dataset.vibeoneRelay !== '1') return;
  const storageKey = 'vibeone_account_target_v2';
  const pendingSessionKey = 'vibeone_account_session_v1';
  const pendingProfileKey = 'vibeone_account_profile_v1';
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
    try {
      if (id && id !== 'picker') localStorage.setItem(storageKey, id);
      else localStorage.removeItem(storageKey);
    } catch (_) {}
  }
  function takePendingSession() {
    try {
      const sid = sessionStorage.getItem(pendingSessionKey) || '';
      if (sid) sessionStorage.removeItem(pendingSessionKey);
      return sid;
    } catch (_) { return ''; }
  }
  function setPendingSession(sid) {
    try {
      if (sid) sessionStorage.setItem(pendingSessionKey, sid);
      else sessionStorage.removeItem(pendingSessionKey);
    } catch (_) {}
  }
  function takePendingProfile() {
    try {
      const p = sessionStorage.getItem(pendingProfileKey) || '';
      if (p) sessionStorage.removeItem(pendingProfileKey);
      return p;
    } catch (_) { return ''; }
  }
  function setPendingProfile(p) {
    try {
      if (p) sessionStorage.setItem(pendingProfileKey, p);
      else sessionStorage.removeItem(pendingProfileKey);
    } catch (_) {}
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
        opening = false;
        await switchDevice(device.binding_id);
        closePanel();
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
      const targetSid = takePendingSession();
      const targetProf = takePendingProfile();
      if (targetSid) {
        state.viewMode = 'session';
        state.currentSessionId = targetSid;
        if (typeof markPendingSessionOpen === 'function') markPendingSessionOpen(targetSid, targetProf || '');
        if (typeof enterSessionView === 'function') enterSessionView();
      }
      if (targetProf && targetProf !== 'muse') {
        state.currentProfile = targetProf;
        try { if (typeof persistCurrentView === 'function') persistCurrentView(); } catch (_) {}
      }
      const composer = document.querySelector('#composer-card');
      if (composer) composer.inert = false;
      await checkAuthAndBoot();
      if (!state.booted) throw new Error('Workspace unavailable');
      remember(device.binding_id);
      VibeRelayUi.renderModeBadge();
      global.VibeSidebarWorkspaces?.refresh();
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
    if (chosen && chosen !== 'muse') {
      const matched = candidates.find(d => d.binding_id === chosen);
      if (matched) return matched;
    }
    if (chosen === 'muse') return;
    if (candidates.length >= 1) return candidates[0];
  }

  async function land(devices, sessionId, cancelled) {
    if (!automatic || state.booted || opening) return;
    if (unavailable) { automatic = false; location.reload(); return; }
    currentLogin = sessionId;
    const device = choose(devices);
    if (device) return device;
    let status = null;
    if (typeof VibeRelayMuse !== 'undefined' && VibeRelayMuse.accountStatus) {
      try { status = await VibeRelayMuse.accountStatus(); } catch (_) { status = null; }
    }
    if (cancelled() || opening || state.booted) return;
    if (!status || !status.enabled) {
      if (!devices.some(eligible)) showUnavailable(devices);
      return;
    }
    cloud = true;
    const composer = document.querySelector('#composer-card');
    if (composer) composer.inert = false;
    VibeRelay.disconnect();
    VibeRelayMuse.useAccount(status);
    state.currentProfile = 'muse';
    const pendingMuseSid = takePendingSession();
    state.currentSessionId = pendingMuseSid;
    state.viewMode = pendingMuseSid ? 'session' : 'home';
    if (pendingMuseSid && typeof markPendingSessionOpen === 'function') markPendingSessionOpen(pendingMuseSid);
    if (typeof applyHomeViewChrome === 'function') applyHomeViewChrome(!pendingMuseSid);
    state.manualClose = false;
    hideOfflineOverlay();
    els.authOverlay.classList.add('hidden');
    state.booted = true;
    statusBadge();
    connectWs();
    if (typeof initWebPush === 'function') initWebPush();
    global.VibeSidebarWorkspaces?.refresh();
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
    const composer = document.querySelector('#composer-card');
    if (composer) composer.inert = true;
    state.manualClose = true;
    if (typeof hideOfflineOverlay === 'function') hideOfflineOverlay();
    if (typeof els !== 'undefined' && els.authOverlay) els.authOverlay.classList.add('hidden');
    if (typeof initWebPush === 'function') initWebPush();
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

  function resetWorkspaceView(targetProfile = '') {
    state.manualClose = true;
    try { state.ws?.close(); } catch (_) {}
    state.ws = null;
    VibeRelay.disconnect();
    state.currentSessionId = '';
    state.currentWorkdir = '';
    state.viewMode = 'home';
    state.switchingToSessionId = '';
    state.switchingToProfile = '';
    state.switchingToView = '';
    state.pendingSessionOpen = false;
    state.currentProfile = targetProfile;
    state.currentProfileEmail = '';
    state.isBusy = false;
    state.bgBusyCount = 0;
    state.bgPermCount = 0;
    state.items = [];
    state.itemsById?.clear?.();
    state.sessionsCache = [];
    state.archivedSessionsCache = [];
    state.sessionsLoaded = false;
    state.sessionsByProfile?.clear?.();
    state.lastSessionByProfile?.clear?.();
    state.pendingPermissions?.clear?.();
    if (typeof clearTabViewState === 'function') clearTabViewState();
    if (typeof VIEW_STORAGE_KEY !== 'undefined') {
      for (const name of ['sessionStorage', 'localStorage']) {
        try { global[name]?.removeItem(VIEW_STORAGE_KEY); } catch (_) {}
      }
    }
    if (typeof applyHomeViewChrome === 'function') applyHomeViewChrome(true);
    if (typeof els !== 'undefined' && els.chatList) els.chatList.innerHTML = '';
    if (typeof els !== 'undefined' && els.emptyState) els.emptyState.classList.remove('hidden');
    if (typeof renderPermissions === 'function') renderPermissions();
  }

  async function switchDevice(bindingId, profileName = '', sessionId = '') {
    if (opening || !bindingId) return;
    opening = true;
    automatic = false;
    try {
      const api = global.createDevicesApi();
      const res = await api.list();
      const list = Array.isArray(res && res.devices) ? res.devices : [];
      const device = list.find(d => d.binding_id === bindingId && eligible(d));
      if (!device) throw new Error('Device offline or unavailable');
      const grant = await api.authorize(device.binding_id);
      if (!grant.ok || grant.binding_id !== device.binding_id || grant.host_id !== device.host_id) {
        throw new Error('Device authorization mismatch');
      }
      const pair = await VibeCrypto.generateKeypair();
      const cleanProfile = profileName && profileName !== 'muse' ? profileName : '';
      resetWorkspaceView(cleanProfile);
      if (sessionId) {
        state.currentSessionId = sessionId;
        state.viewMode = 'session';
        if (typeof markPendingSessionOpen === 'function') markPendingSessionOpen(sessionId, cleanProfile);
        if (typeof enterSessionView === 'function') enterSessionView();
      }
      cloud = false;
      unavailable = false;
      credential = {
        bindingId: device.binding_id, deviceId: device.host_id,
        relayUrl: location.origin, publicKeyB64: pair.publicKeyB64, privateJwk: pair.privateJwk,
      };
      VibeTransport.useAccountHost(device.host_id);
      await VibeRelay.connectAccount();
      remember(device.binding_id);
      const composer = document.querySelector('#composer-card');
      if (composer) composer.inert = false;
      state.booted = true;
      state.manualClose = false;
      hideOfflineOverlay();
      els.authOverlay?.classList.add('hidden');
      VibeRelayUi?.renderModeBadge?.();
      global.VibeSidebarWorkspaces?.syncWorkspaceChrome?.();
      if (typeof renderProfileHeader === 'function') renderProfileHeader();
      if (typeof renderProfileList === 'function') renderProfileList();
      if (typeof connectWs === 'function') connectWs();
      if (typeof loadProfiles === 'function') loadProfiles();
      if (typeof loadSidebarSessions === 'function') loadSidebarSessions(true);
      global.VibeSidebarWorkspaces?.refresh?.();
      if (typeof showToast === 'function') {
        showToast(cleanProfile ? `已切换: ${device.name} / ${cleanProfile}` : `已切换: ${device.name}`);
      }
    } catch (err) {
      if (typeof showToast === 'function') showToast('切换失败，请确认目标设备在线', true);
      throw err;
    } finally {
      opening = false;
    }
  }

  async function switchToMuse(sessionId = '') {
    if (opening) return;
    if (cloud) {
      if (sessionId && sessionId !== state.currentSessionId && typeof sendWs === 'function') {
        sendWs({ type: 'switch_session', session_id: sessionId });
      }
      return;
    }
    if (typeof VibeRelayMuse === 'undefined' || !VibeRelayMuse.accountStatus) return;
    opening = true;
    automatic = false;
    try {
      const status = await VibeRelayMuse.accountStatus();
      if (!status || !status.enabled) throw new Error('Muse unavailable');
      resetWorkspaceView('muse');
      if (sessionId) {
        state.currentSessionId = sessionId;
        state.viewMode = 'session';
        if (typeof markPendingSessionOpen === 'function') markPendingSessionOpen(sessionId, 'muse');
        if (typeof enterSessionView === 'function') enterSessionView();
      }
      credential = null;
      cloud = true;
      unavailable = false;
      remember('muse');
      VibeRelayMuse.useAccount(status);
      const composer = document.querySelector('#composer-card');
      if (composer) composer.inert = false;
      state.booted = true;
      state.manualClose = false;
      hideOfflineOverlay();
      els.authOverlay?.classList.add('hidden');
      statusBadge();
      global.VibeSidebarWorkspaces?.syncWorkspaceChrome?.();
      if (typeof renderProfileHeader === 'function') renderProfileHeader();
      if (typeof renderProfileList === 'function') renderProfileList();
      if (typeof connectWs === 'function') connectWs();
      if (typeof loadSidebarSessions === 'function') loadSidebarSessions(true);
      global.VibeSidebarWorkspaces?.refresh?.();
      if (typeof showToast === 'function') showToast('已切换: 云端 Muse');
    } catch (err) {
      if (typeof showToast === 'function') showToast('云端 Muse 暂不可用', true);
      throw err;
    } finally {
      opening = false;
    }
  }

  async function restore() {
    try { chosen = sessionStorage.getItem(storageKey) || localStorage.getItem(storageKey) || ''; } catch (_) {}
    const qs = new URLSearchParams(location.search);
    const qsDevice = (qs.get('device') || '').trim();
    const qsCloud = qs.get('cloud') === '1';
    const qsProfile = (qs.get('profile') || '').trim();
    const qsSession = (qs.get('session') || '').trim();
    if (qsCloud) {
      chosen = 'muse';
      if (qsSession) setPendingSession(qsSession);
      setPendingProfile('');
    } else if (qsDevice) {
      if (qsSession) setPendingSession(qsSession);
      if (qsProfile && qsProfile !== 'muse') setPendingProfile(qsProfile);
    }
    if (qsCloud || qsDevice) {
      try { history.replaceState(null, '', location.pathname); } catch (_) {}
    }
    if (typeof VibeRelay !== 'undefined' && VibeRelay.purgeLegacyCredentials) {
      VibeRelay.purgeLegacyCredentials();
    }
    const showRelayLandingOverlay = () => {
      const en = document.documentElement.lang === 'en';
      showOfflineOverlay(en ? global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN['登录账号或连接工作设备。'] : '登录账号或连接工作设备。');
      const h1 = document.querySelector('#offline-overlay h1');
      if (h1) h1.textContent = 'VibeOne Relay';
    };
    try {
      const account = await global.createPasskeyAccountApi().me();
      currentLogin = account.sessions?.find(session => session.current)?.session_id || '';
      automatic = chosen !== 'picker';
      if (automatic && typeof global.createDevicesApi === 'function') {
        try {
          const devicesApi = global.createDevicesApi();
          const res = await devicesApi.list();
          const list = Array.isArray(res && res.devices) ? res.devices : [];
          if (qsDevice) {
            const matched = list.find(d => (d.host_id === qsDevice || d.binding_id === qsDevice) && eligible(d));
            if (matched) chosen = matched.binding_id;
          }
          let selected = await land(list, currentLogin, () => false);
          if (!selected && !state.booted && !unavailable && chosen !== 'muse') {
            selected = list.find(eligible) || null;
          }
          if (selected) {
            await connect(selected, devicesApi, () => false);
            if (state.booted) return true;
          }
          if (state.booted || unavailable) return true;
        } catch (_) {}
      }
      showRelayLandingOverlay();
      openPanel();
    } catch (err) {
      showRelayLandingOverlay();
      if (chosen) openPanel();
    }
    return true;
  }

  global.VibeAccountWorkspace = {
    get cloud() { return cloud; },
    openMuse(sessionId = '') {
      if (state.booted && !sessionId) return switchToMuse();
      setPendingSession(sessionId); setPendingProfile(''); remember('muse'); location.reload();
    },
    openDevice(bindingId, sessionId = '', profileName = '') {
      if (state.booted && !sessionId) return switchDevice(bindingId, profileName);
      setPendingSession(sessionId); setPendingProfile(profileName); remember(bindingId); location.reload();
    },
    switchDevice, switchToMuse,
    get credential() { return credential; },
    install(open, close) { openPanel = open; closePanel = close; },
    signedIn() { remember(''); automatic = !state.booted; },
    enter() { automatic = !state.booted && chosen !== 'picker'; },
    choose, land, connect, leave, restore, logout,
    closed(code) {
      if (code !== 4003 || !state.booted || !credential) return;
      const curBinding = credential.bindingId;
      global.createPasskeyAccountApi?.().me().then(async () => {
        try {
          const res = await global.createDevicesApi?.().list();
          const list = Array.isArray(res && res.devices) ? res.devices : [];
          const dev = list.find(d => d.binding_id === curBinding);
          if (!dev || dev.status === 'revoked') {
            leave();
            return;
          }
          // Host is merely offline / restarting: stay in workspace instead of kicking to account modal
          if (typeof els !== 'undefined' && els.connDot) {
            els.connDot.className = 'w-2 h-2 rounded-full bg-rose-500 shrink-0';
          }
          global.VibeSidebarWorkspaces?.refresh?.();
        } catch (_) {}
      }).catch((err) => {
        if (err && err.code === 'unauthorized') leave();
      });
    },
  };
})(window);
