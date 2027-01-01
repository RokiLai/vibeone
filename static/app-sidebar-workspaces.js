// Unified hierarchical Device -> Account dropdown for Relay mode (with standalone Cloud Muse).
(function initSidebarWorkspaces(global) {
  if (typeof document === 'undefined' || document.body?.dataset?.vibeoneRelay !== '1') return;

  let devices = [];
  let remoteProfiles = new Map();
  let deviceSummaries = new Map();
  let loadingIds = new Set();
  let museEnabled = false;
  let refreshInFlight = null;
  let eventSource = null;
  let openRemoteMenu = '';
  let remoteBusy = '';

  const t = (zh) => (document.documentElement.lang === 'en'
    ? (global.__VIBEONE_ACCOUNT_PANEL_ZH_TO_EN?.[zh] || global.__VIBEONE_ZH_TO_EN?.[zh] || zh)
    : zh);

  const isReady = () => Boolean(global.VibeAccountWorkspace?.credential || global.VibeAccountWorkspace?.cloud);

  function syncWorkspaceChrome() {
    const isMuse = Boolean(global.VibeAccountWorkspace?.cloud);
    const profSec = document.getElementById('sidebar-profile-section');
    const newDirBtn = document.getElementById('btn-sidebar-new');
    const newGenBtn = document.getElementById('btn-sidebar-new-general');
    // Keep the unified device/account dropdown always visible so users can switch back from Cloud Muse
    if (profSec) profSec.classList.remove('hidden');
    if (newDirBtn) newDirBtn.classList.toggle('hidden', isMuse);
    const homePickDirBtn = document.getElementById('btn-home-pick-dir');
    if (homePickDirBtn) homePickDirBtn.classList.toggle('hidden', isMuse);
    const actionsRow = newGenBtn?.parentElement;
    if (actionsRow) {
      actionsRow.classList.toggle('grid-cols-1', isMuse);
      actionsRow.classList.toggle('grid-cols-2', !isMuse);
    }
  }

  function formatHeader(profileLabel) {
    syncWorkspaceChrome();
    if (!isReady()) return null;
    const isCloudMuse = Boolean(global.VibeAccountWorkspace.cloud);
    const dot = document.querySelector('#btn-profile-toggle span.rounded-full');
    if (dot) dot.style.background = isCloudMuse ? '#e879f9' : '#34d399';
    if (isCloudMuse) return t('云端 Muse');
    const activeBindingId = global.VibeAccountWorkspace.credential?.bindingId || '';
    const activeDevice = devices.find(d => d.binding_id === activeBindingId);
    const devName = activeDevice?.name || '';
    if (!devName) return profileLabel;
    return profileLabel ? `${devName} / ${profileLabel}` : devName;
  }

  function deviceHeaderHtml(name, online, isCur, unreadCount = 0, actionHtml = '', first = false) {
    const dot = online ? '#34d399' : '#64748b';
    const unreadBadge = !isCur && online && unreadCount > 0 && typeof buildProfileUnreadBadgeHtml === 'function'
      ? buildProfileUnreadBadgeHtml(unreadCount)
      : '';
    const badge = isCur
      ? ''
      : (!online ? '' : unreadBadge);
    return `
      <div class="flex items-center justify-between gap-2 px-1" style="padding-top:8px;padding-bottom:2px;${first ? '' : 'margin-top:6px;border-top:1px solid rgba(148,163,184,.28)'}">
        <span class="flex items-center gap-1.5 min-w-0" style="height:26px">
          <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:${dot}"></span>
          <span class="text-[11px] font-semibold ${online ? 'text-slate-200' : 'text-slate-500'} truncate">${escapeHtml(name)}</span>
        </span>
        <span class="flex items-center gap-1 shrink-0" style="height:26px">${badge}${actionHtml}</span>
      </div>`;
  }

  function renderRemoteAccountRow(d, p) {
    const isCodex = p.backend === 'codex';
    const tag = isCodex
      ? '<span class="mr-1.5 w-10 whitespace-nowrap text-center py-[1px] rounded bg-emerald-500/20 text-emerald-300 text-[9px] border border-emerald-500/30 shrink-0">Codex</span>'
      : '<span class="mr-1.5 w-10 whitespace-nowrap text-center py-[1px] rounded bg-blue-500/20 text-blue-300 text-[9px] border border-blue-500/30 shrink-0">Agy</span>';
    const logged = Boolean(p.logged_in);
    const email = logged ? String(p.email || '').trim() : '';
    const label = typeof profileLabel === 'function'
      ? profileLabel(p)
      : (email || (p.name === 'default' ? 'agy' : (p.name || t('未登录'))));
    const sub = logged ? (email ? '' : t('已登录')) : t('未登录');
    const dupTag = typeof profileDuplicateTag === 'function' ? profileDuplicateTag(p) : '';
    const busyTag = Number(p.busy_count) > 0
      ? `<span class="text-[9px] px-1.5 leading-tight rounded-full bg-blue-500/20 text-blue-300 border border-blue-500/35 shrink-0">${Number(p.busy_count)} ${escapeHtml(t('运行中'))}</span>`
      : '';
    const unreadTag = typeof buildProfileUnreadBadgeHtml === 'function'
      ? buildProfileUnreadBadgeHtml(p.unread_count)
      : '';
    const key = `${d.binding_id}::${p.name}`;
    const isOpen = openRemoteMenu === key;
    const isBusy = remoteBusy === key;
    const attrs = `data-remote-binding="${escapeHtml(d.binding_id)}" data-remote-profile="${escapeHtml(p.name)}"`;
    const icon = (path, cls) => `<svg class="w-3.5 h-3.5 ${cls} shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="${path}"/></svg>`;
    const reloadPath = 'M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99';
    const delPath = 'M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0';
    const item = (act, label, ic, cls) => `<button type="button" role="menuitem" data-remote-act="${act}" ${attrs} class="w-full px-3 py-1.5 text-left text-[11px] whitespace-nowrap ${cls} hover:bg-bg/80 flex items-center gap-2 transition">${ic}<span>${escapeHtml(t(label))}</span></button>`;
    const menu = isOpen
      ? `<div role="menu" style="min-width:132px;width:max-content" class="absolute right-0 top-full mt-1 z-50 py-1 rounded-xl border border-border/80 bg-card shadow-xl">${
          p.logged_in ? item('reload', '热重载', icon(reloadPath, 'text-blue-300'), 'text-slate-200') : ''
        }${p.deletable !== false ? item('delete', '删除账号', icon(delPath, ''), 'text-rose-300') : ''}</div>`
      : '';
    const dotsPath = 'M6.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM12.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM18.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0z';
    const menuBtn = `
      <div class="relative shrink-0" data-remote-menu-wrap="1">
        <button type="button" data-remote-act="menu" ${attrs} ${remoteBusy ? 'disabled' : ''} title="${escapeHtml(t('更多操作'))}"
          class="p-1 rounded-lg border ${isOpen ? 'border-blue-500/50 bg-card text-slate-200' : 'border-border/50 bg-bg/80 hover:bg-card text-slate-400 hover:text-slate-200'} active:scale-95 transition shrink-0 disabled:opacity-50">
          ${isBusy ? icon(reloadPath, 'text-blue-300 animate-spin') : icon(dotsPath, '')}
        </button>${menu}
      </div>`;
    return `
      <div class="flex items-center gap-1">
      <button type="button" ${attrs}
        class="flex-1 min-w-0 flex items-center justify-between gap-2 px-2.5 py-1 rounded-lg text-left text-[11px] transition ${
          logged
            ? 'bg-bg/80 hover:bg-card border border-border/50 text-slate-200'
            : 'bg-bg/50 hover:bg-card/70 border border-amber-500/30 text-slate-300'
        }">
        <span class="min-w-0 flex-1 flex items-center">
          ${tag}
          <span class="min-w-0 flex items-baseline gap-1.5">
            <span class="font-medium truncate">${escapeHtml(label)}</span>${unreadTag}
            <span class="text-[10px] opacity-60 truncate">${escapeHtml(sub)}</span>${dupTag}
          </span>
        </span>
        ${busyTag}
      </button>
      ${menuBtn}
      </div>`;
  }

  async function runRemoteAction(act, bindingId, profile, force = false) {
    const d = devices.find(x => x.binding_id === bindingId);
    const api = global.createDevicesApi?.();
    if (!d || !api || !global.VibeRelayProfiles?.deviceAction) return;
    const label = profile === 'default' ? 'agy' : profile;
    if (act === 'delete' && !force && !window.confirm(`${t('确定删除账号')}「${label}」？`)) return;
    remoteBusy = `${bindingId}::${profile}`;
    openRemoteMenu = '';
    if (typeof renderProfileList === 'function') renderProfileList();
    const toast = (m, err) => { if (typeof showToast === 'function') showToast(m, err); };
    try {
      if (act === 'reload') toast(`${t('正在热重载账号')} ${label}...`);
      await global.VibeRelayProfiles.deviceAction(d, api, act === 'reload' ? '/api/profile/reload' : '/api/profile/delete', { profile, force });
      toast(act === 'reload' ? `${t('账号')} ${label} ${t('热重载成功')}` : `${t('已删除账号')}: ${label}`);
    } catch (err) {
      if (err && err.status === 409 && err.data && err.data.needs_confirm && !force) {
        remoteBusy = '';
        if (window.confirm(err.data.detail || `${t('账号')} ${label} ${t('有任务正在运行，确定强制执行吗？')}`)) {
          return runRemoteAction(act, bindingId, profile, true);
        }
      } else {
        toast(String((err && err.message) || err), true);
      }
    } finally {
      remoteBusy = '';
    }
    try {
      remoteProfiles.set(bindingId, await global.VibeRelayProfiles.fetchDeviceProfiles(d, api));
    } catch (_) {}
    if (typeof renderProfileList === 'function') renderProfileList();
  }

  function getRemoteUnreadTotal() {
    if (!isReady()) return 0;
    const activeBindingId = global.VibeAccountWorkspace?.credential?.bindingId || '';
    const activeDeviceId = global.VibeAccountWorkspace?.credential?.deviceId || '';
    let total = 0;
    const seenHosts = new Set();
    devices.forEach(d => {
      if (!d || d.binding_id === activeBindingId || !d.online || d.status !== 'active') return;
      seenHosts.add(d.host_id);
      const pushed = deviceSummaries.get(d.host_id);
      if (pushed && pushed.online) {
        total += Math.max(0, Number(pushed.unread) || 0);
        return;
      }
      const list = remoteProfiles.get(d.binding_id) || [];
      list.forEach(p => {
        if (p && p.name !== 'muse' && p.backend !== 'muse') {
          total += Math.max(0, Number(p.unread_count) || 0);
        }
      });
    });
    deviceSummaries.forEach((s, hostId) => {
      if (!seenHosts.has(hostId) && hostId !== activeDeviceId && s && s.online) {
        total += Math.max(0, Number(s.unread) || 0);
      }
    });
    return total;
  }

  function renderHierarchy(box, currentRowsHtml, addBtnsHtml) {
    syncWorkspaceChrome();
    if (!box || !isReady()) return false;
    const activeBindingId = global.VibeAccountWorkspace.credential?.bindingId || '';
    const isCloudMuse = Boolean(global.VibeAccountWorkspace.cloud);
    const activeDevice = devices.find(d => d.binding_id === activeBindingId) || null;
    const parts = [];

    // 1. All bound computers in a stable order (active device keeps its slot; online first, offline last)
    const activeGroupHtml = () => `
        <div class="space-y-1 pb-1" data-device-group="${escapeHtml(activeBindingId || 'active')}">
          ${deviceHeaderHtml(activeDevice?.name || t('当前工作台'), true, true, 0, addBtnsHtml, parts.length === 0)}
          <div class="pl-2 space-y-1">
            ${currentRowsHtml || '<div class="text-[11px] text-slate-500 px-2 py-1">未检测到可用账号配置</div>'}
          </div>
        </div>`;
    const others = devices
      .filter(d => d.status !== 'revoked')
      .sort((a, b) => Number(Boolean(b.online)) - Number(Boolean(a.online)));
    if (!isCloudMuse && !activeDevice) parts.push(activeGroupHtml());

    others.forEach(d => {
      if (!isCloudMuse && d.binding_id === activeBindingId) { parts.push(activeGroupHtml()); return; }
      const online = Boolean(d.online && d.status === 'active');
      if (!online) {
        parts.push(`<div class="pb-1 opacity-70" data-device-group="${escapeHtml(d.binding_id)}">${deviceHeaderHtml(d.name, false, false, 0, '', parts.length === 0)}</div>`);
        return;
      }
      const list = (remoteProfiles.get(d.binding_id) || []).filter(p => p && p.name !== 'muse' && p.backend !== 'muse');
      const pushed = deviceSummaries.get(d.host_id);
      const devUnread = pushed && pushed.online
        ? Math.max(0, Number(pushed.unread) || 0)
        : list.reduce((acc, p) => acc + Math.max(0, Number(p.unread_count) || 0), 0);
      let bodyHtml = '';
      if (list.length) {
        bodyHtml = list.map(p => renderRemoteAccountRow(d, p)).join('');
      } else if (loadingIds.has(d.binding_id)) {
        bodyHtml = `<div class="text-[11px] text-slate-500 px-2 py-1">${escapeHtml(t('正在加载账号...'))}</div>`;
      } else {
        bodyHtml = `
          <button type="button" data-remote-binding="${escapeHtml(d.binding_id)}" data-remote-profile=""
            class="w-full flex items-center justify-between gap-2 px-2.5 py-1 rounded-lg text-left text-[11px] bg-bg/80 hover:bg-card border border-border/50 text-slate-200 transition">
            <span>${escapeHtml(d.name)}</span>
            <span class="text-[10px] text-slate-400">${escapeHtml(t('切换'))}</span>
          </button>`;
      }
      parts.push(`
        <div class="space-y-1 pb-1" data-device-group="${escapeHtml(d.binding_id)}">
          ${deviceHeaderHtml(d.name, true, false, devUnread, '', parts.length === 0)}
          <div class="pl-2 space-y-1">${bodyHtml}</div>
        </div>`);
    });

    // 3. Standalone Cloud Muse (never nested under any computer)
    if (museEnabled || isCloudMuse) {
      parts.push(`
        <div class="space-y-1 pt-0.5" data-device-group="muse">
          <div class="flex items-center gap-2 px-1" style="padding-top:8px;padding-bottom:2px;${parts.length === 0 ? '' : 'margin-top:6px;border-top:1px solid rgba(148,163,184,.28)'}">
            <span class="flex items-center gap-1.5 min-w-0" style="height:26px">
              <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:#e879f9"></span>
              <span class="text-[11px] font-semibold text-slate-200 truncate">${escapeHtml(t('云端 Muse'))}</span>
            </span>
          </div>
          <div class="pl-2 flex items-center gap-1">
            <button type="button" data-remote-muse="1"
              class="flex-1 min-w-0 flex items-center justify-between gap-2 px-2.5 py-1 rounded-lg text-left text-[11px] transition ${
                isCloudMuse
                  ? 'bg-blue-600/25 border border-blue-500/45 text-blue-100'
                  : 'bg-bg/80 hover:bg-card border border-border/50 text-slate-200'
              }">
              <span class="min-w-0 flex-1 flex items-center">
                <span class="mr-1.5 w-10 whitespace-nowrap text-center py-[1px] rounded text-[9px] shrink-0" style="background:rgba(232,121,249,.18);color:#f0abfc;border:1px solid rgba(232,121,249,.35)">Muse</span>
                <span class="min-w-0 flex items-baseline gap-1.5">
                  <span class="text-[10px] opacity-60 truncate">${escapeHtml(t('云端常驻'))}</span>
                </span>
              </span>
            </button>
            <span class="w-6 shrink-0" aria-hidden="true"></span>
          </div>
        </div>`);
    }

    const prevScrollTop = box.scrollTop;
    box.innerHTML = parts.join('');
    box.scrollTop = prevScrollTop;
    box.querySelectorAll('[data-remote-act]').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const act = btn.dataset.remoteAct;
        const key = `${btn.dataset.remoteBinding}::${btn.dataset.remoteProfile}`;
        if (act === 'menu') {
          openRemoteMenu = openRemoteMenu === key ? '' : key;
          if (typeof renderProfileList === 'function') renderProfileList();
          return;
        }
        runRemoteAction(act, btn.dataset.remoteBinding, btn.dataset.remoteProfile);
      });
    });
    box.querySelectorAll('[data-remote-binding]:not([data-remote-act])').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        global.VibeAccountWorkspace.switchDevice(btn.dataset.remoteBinding, btn.dataset.remoteProfile || '');
      });
    });
    const museBtn = box.querySelector('[data-remote-muse]');
    if (museBtn && !isCloudMuse) {
      museBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        global.VibeAccountWorkspace.switchToMuse();
      });
    }
    return true;
  }

  function applyEventMessage(ev) {
    if (!ev || typeof ev !== 'object') return;
    if (ev.type === 'snapshot' && ev.devices && typeof ev.devices === 'object') {
      Object.entries(ev.devices).forEach(([hostId, info]) => {
        if (!info || typeof info !== 'object') return;
        deviceSummaries.set(hostId, {
          online: Boolean(info.online),
          unread: Math.max(0, Number(info.unread) || 0),
          busy: Math.max(0, Number(info.busy) || 0),
        });
        const dev = devices.find(d => d.host_id === hostId);
        if (dev) dev.online = Boolean(info.online);
      });
      if (typeof renderProfileList === 'function') renderProfileList();
      if (typeof global.refreshAllUnreadBadges === 'function') global.refreshAllUnreadBadges();
    } else if (ev.type === 'device_presence' && ev.device_id) {
      const online = Boolean(ev.online);
      const prev = deviceSummaries.get(ev.device_id) || { unread: 0, busy: 0 };
      deviceSummaries.set(ev.device_id, online ? { online: true, unread: prev.unread, busy: prev.busy } : { online: false, unread: 0, busy: 0 });
      const dev = devices.find(d => d.host_id === ev.device_id);
      if (dev) {
        dev.online = online;
        if (!online) remoteProfiles.delete(dev.binding_id);
      } else if (online) {
        refresh({ fetchProfiles: false });
      }
      if (typeof renderProfileList === 'function') renderProfileList();
      if (typeof global.refreshAllUnreadBadges === 'function') global.refreshAllUnreadBadges();
    } else if (ev.type === 'device_summary' && ev.device_id) {
      deviceSummaries.set(ev.device_id, {
        online: true,
        unread: Math.max(0, Number(ev.unread) || 0),
        busy: Math.max(0, Number(ev.busy) || 0),
      });
      const dev = devices.find(d => d.host_id === ev.device_id);
      if (dev) dev.online = true;
      if (typeof renderProfileList === 'function') renderProfileList();
      if (typeof global.refreshAllUnreadBadges === 'function') global.refreshAllUnreadBadges();
    }
  }

  function ensureEventStream() {
    if (eventSource || typeof global.EventSource !== 'function' || !isReady()) return;
    try {
      const es = new global.EventSource('/relay/v2/account/events', { withCredentials: true });
      es.onmessage = (e) => {
        try { applyEventMessage(JSON.parse(e.data)); } catch (_) {}
      };
      es.onerror = () => {
        if (es.readyState === global.EventSource.CLOSED) {
          eventSource = null;
        }
      };
      eventSource = es;
    } catch (_) {}
  }

  async function refresh(opts = {}) {
    if (!isReady()) return;
    ensureEventStream();
    const fetchProfiles = opts.fetchProfiles !== false;
    if (refreshInFlight) return refreshInFlight;
    refreshInFlight = (async () => {
      try {
        const api = global.createDevicesApi?.();
        const activeBindingId = global.VibeAccountWorkspace?.credential?.bindingId || '';
        const isCloudMuse = Boolean(global.VibeAccountWorkspace?.cloud);
        const [devRes, museRes] = await Promise.all([
          api ? api.list().catch(() => null) : Promise.resolve(null),
          !isCloudMuse && typeof VibeRelayMuse !== 'undefined' && VibeRelayMuse.accountStatus
            ? VibeRelayMuse.accountStatus().catch(() => null)
            : Promise.resolve(isCloudMuse ? { enabled: true } : null),
        ]);
        if (devRes && Array.isArray(devRes.devices)) devices = devRes.devices;
        if (museRes) museEnabled = Boolean(museRes.enabled);
        if (typeof renderProfileHeader === 'function') renderProfileHeader();
        if (typeof renderProfileList === 'function') renderProfileList();

        const others = devices.filter(d => d.status === 'active' && d.online && d.binding_id !== activeBindingId);
        if (fetchProfiles && others.length && api && global.VibeRelayProfiles) {
          others.forEach(d => loadingIds.add(d.binding_id));
          if (typeof renderProfileList === 'function') renderProfileList();
          await Promise.all(others.map(async d => {
            try {
              const list = await global.VibeRelayProfiles.fetchDeviceProfiles(d, api);
              remoteProfiles.set(d.binding_id, list);
            } catch (_) {
              if (!remoteProfiles.has(d.binding_id)) remoteProfiles.set(d.binding_id, []);
            } finally {
              loadingIds.delete(d.binding_id);
            }
          }));
          if (typeof renderProfileList === 'function') renderProfileList();
        }
        if (typeof global.refreshAllUnreadBadges === 'function') global.refreshAllUnreadBadges();
      } finally {
        refreshInFlight = null;
      }
    })();
    return refreshInFlight;
  }

  document.addEventListener('click', (e) => {
    if (!openRemoteMenu || e.target?.closest?.('[data-remote-menu-wrap]')) return;
    openRemoteMenu = '';
    if (typeof renderProfileList === 'function') renderProfileList();
  });

  const toggleBtn = document.getElementById('btn-profile-toggle');
  if (toggleBtn) toggleBtn.addEventListener('click', () => { refresh({ fetchProfiles: true }); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && isReady()) {
      ensureEventStream();
      refresh({ fetchProfiles: false });
    }
  });

  function prepareSwitch(prevBindingId, nextBindingId, nextProfile = '') {
    if (prevBindingId && typeof state !== 'undefined' && Array.isArray(state.profiles) && state.profiles.length) {
      remoteProfiles.set(
        prevBindingId,
        state.profiles.filter(p => p && p.name !== 'muse' && p.backend !== 'muse').map(p => ({ ...p, is_current: false })),
      );
    }
    if (nextBindingId && typeof state !== 'undefined') {
      if (remoteProfiles.has(nextBindingId)) {
        const cached = remoteProfiles.get(nextBindingId) || [];
        const activeName = nextProfile === 'default' && !cached.some(p => p && p.name === 'default') ? 'agy' : nextProfile;
        state.profiles = cached.map((p, idx) => ({
          ...p,
          is_current: activeName ? p.name === activeName : idx === 0,
        }));
        const curObj = state.profiles.find(p => p.is_current);
        if (curObj && curObj.email) state.currentProfileEmail = curObj.email;
      } else if (prevBindingId && prevBindingId !== nextBindingId) {
        state.profiles = [];
        state.currentProfileEmail = '';
      }
    }
  }

  global.VibeSidebarWorkspaces = { refresh, syncWorkspaceChrome, getRemoteUnreadTotal, applyEventMessage, prepareSwitch };
  global.formatRelayProfileHeader = formatHeader;
  global.renderRelayHierarchyProfiles = renderHierarchy;
})(window);
