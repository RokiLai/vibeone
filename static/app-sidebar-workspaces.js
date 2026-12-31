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

  function deviceHeaderHtml(name, online, isCur, unreadCount = 0) {
    const dot = online ? '#34d399' : '#64748b';
    const unreadBadge = !isCur && online && unreadCount > 0 && typeof buildProfileUnreadBadgeHtml === 'function'
      ? buildProfileUnreadBadgeHtml(unreadCount)
      : '';
    const badge = isCur
      ? `<span class="text-[9px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-200 border border-blue-500/35 shrink-0">${escapeHtml(t('当前'))}</span>`
      : (!online ? `<span class="text-[9px] px-1.5 py-0.5 rounded-full bg-slate-700/70 text-slate-400 shrink-0">${escapeHtml(t('离线'))}</span>` : unreadBadge);
    return `
      <div class="flex items-center justify-between gap-1.5 px-1.5 pt-1.5 pb-1">
        <span class="flex items-center gap-1.5 min-w-0">
          <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:${dot}"></span>
          <span class="text-[11px] font-semibold ${online ? 'text-slate-200' : 'text-slate-500'} truncate">${escapeHtml(name)}</span>
        </span>
        ${badge}
      </div>`;
  }

  function renderRemoteAccountRow(d, p) {
    const name = p.name === 'default' ? 'agy' : p.name;
    const isCodex = p.backend === 'codex';
    const tag = isCodex
      ? '<span class="mr-1.5 w-[36px] text-center py-[1px] rounded bg-emerald-500/20 text-emerald-300 text-[9px] border border-emerald-500/30 shrink-0">Codex</span>'
      : '<span class="mr-1.5 w-[36px] text-center py-[1px] rounded bg-blue-500/20 text-blue-300 text-[9px] border border-blue-500/30 shrink-0">Agy</span>';
    const sub = p.logged_in ? (p.email || '已登录') : '未登录';
    const busyTag = Number(p.busy_count) > 0
      ? `<span class="ml-1 text-[9px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-300 border border-blue-500/35 shrink-0">${Number(p.busy_count)} ${escapeHtml(t('运行中'))}</span>`
      : '';
    const unreadTag = typeof buildProfileUnreadBadgeHtml === 'function'
      ? buildProfileUnreadBadgeHtml(p.unread_count)
      : '';
    return `
      <button type="button" data-remote-binding="${escapeHtml(d.binding_id)}" data-remote-profile="${escapeHtml(p.name)}"
        class="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-left text-[11px] bg-bg/80 hover:bg-card border border-border/50 text-slate-200 transition">
        <span class="min-w-0 truncate flex items-center">
          ${tag}
          <span class="font-medium shrink-0">${escapeHtml(name)}</span>
          <span class="text-[10px] opacity-80 ml-1 truncate">${escapeHtml(sub)}</span>
          ${busyTag}${unreadTag}
        </span>
        <span class="text-[10px] shrink-0 text-slate-400">${escapeHtml(t('切换'))}</span>
      </button>`;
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

    // 1. Current active computer (with full account controls & add buttons)
    if (!isCloudMuse) {
      parts.push(`
        <div class="space-y-1 pb-2 border-b border-border/50" data-device-group="${escapeHtml(activeBindingId || 'active')}">
          ${deviceHeaderHtml(activeDevice?.name || t('当前工作台'), true, true)}
          <div class="pl-2 space-y-1">
            ${currentRowsHtml || '<div class="text-[11px] text-slate-500 px-2 py-1">未检测到可用账号配置</div>'}
            ${addBtnsHtml || ''}
          </div>
        </div>`);
    }

    // 2. Other bound computers (online first, offline collapsed at bottom)
    const others = devices
      .filter(d => d.binding_id !== activeBindingId && d.status !== 'revoked')
      .sort((a, b) => Number(Boolean(b.online)) - Number(Boolean(a.online)));

    others.forEach(d => {
      const online = Boolean(d.online && d.status === 'active');
      if (!online) {
        parts.push(`<div class="pb-1 border-b border-border/40 opacity-70" data-device-group="${escapeHtml(d.binding_id)}">${deviceHeaderHtml(d.name, false, false)}</div>`);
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
            class="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-left text-[11px] bg-bg/80 hover:bg-card border border-border/50 text-slate-200 transition">
            <span>${escapeHtml(d.name)}</span>
            <span class="text-[10px] text-slate-400">${escapeHtml(t('切换'))}</span>
          </button>`;
      }
      parts.push(`
        <div class="space-y-1 pb-2 border-b border-border/50" data-device-group="${escapeHtml(d.binding_id)}">
          ${deviceHeaderHtml(d.name, true, false, devUnread)}
          <div class="pl-2 space-y-1">${bodyHtml}</div>
        </div>`);
    });

    // 3. Standalone Cloud Muse (never nested under any computer)
    if (museEnabled || isCloudMuse) {
      parts.push(`
        <div class="space-y-1 pt-0.5" data-device-group="muse">
          <div class="flex items-center justify-between gap-1.5 px-1.5 pt-1 pb-0.5">
            <span class="flex items-center gap-1.5 min-w-0">
              <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:#e879f9"></span>
              <span class="text-[11px] font-semibold text-slate-200 truncate">${escapeHtml(t('云端 Muse'))}</span>
            </span>
            ${isCloudMuse ? `<span class="text-[9px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-200 border border-blue-500/35 shrink-0">${escapeHtml(t('当前'))}</span>` : ''}
          </div>
          <div class="pl-2">
            <button type="button" data-remote-muse="1"
              class="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-left text-[11px] transition ${
                isCloudMuse
                  ? 'bg-blue-600/25 border border-blue-500/45 text-blue-100'
                  : 'bg-bg/80 hover:bg-card border border-border/50 text-slate-200'
              }">
              <span class="min-w-0 truncate flex items-center">
                <span class="mr-1.5 w-[36px] text-center py-[1px] rounded text-[9px] shrink-0" style="background:rgba(232,121,249,.18);color:#f0abfc;border:1px solid rgba(232,121,249,.35)">Muse</span>
                <span class="font-medium shrink-0">muse</span>
                <span class="text-[10px] opacity-80 ml-1 truncate">${escapeHtml(t('云端常驻'))}</span>
              </span>
              <span class="text-[10px] shrink-0 ${isCloudMuse ? 'text-emerald-300' : 'text-slate-400'}">${escapeHtml(isCloudMuse ? t('当前') : t('切换'))}</span>
            </button>
          </div>
        </div>`);
    }

    box.innerHTML = parts.join('');
    box.querySelectorAll('[data-remote-binding]').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const picker = document.getElementById('profile-list');
        if (picker) picker.classList.add('hidden');
        if (typeof state !== 'undefined') state.profilePickerOpen = false;
        global.VibeAccountWorkspace.switchDevice(btn.dataset.remoteBinding, btn.dataset.remoteProfile || '');
      });
    });
    const museBtn = box.querySelector('[data-remote-muse]');
    if (museBtn && !isCloudMuse) {
      museBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const picker = document.getElementById('profile-list');
        if (picker) picker.classList.add('hidden');
        if (typeof state !== 'undefined') state.profilePickerOpen = false;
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

  const toggleBtn = document.getElementById('btn-profile-toggle');
  if (toggleBtn) toggleBtn.addEventListener('click', () => { refresh({ fetchProfiles: true }); });
  const refreshBtn = document.getElementById('btn-sidebar-refresh');
  if (refreshBtn) refreshBtn.addEventListener('click', () => { refresh({ fetchProfiles: true }); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && isReady()) {
      ensureEventStream();
      refresh({ fetchProfiles: false });
    }
  });

  global.VibeSidebarWorkspaces = { refresh, syncWorkspaceChrome, getRemoteUnreadTotal, applyEventMessage };
  global.formatRelayProfileHeader = formatHeader;
  global.renderRelayHierarchyProfiles = renderHierarchy;
})(window);
