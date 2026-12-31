// Unified hierarchical Device -> Account dropdown for Relay mode (with standalone Cloud Muse).
(function initSidebarWorkspaces(global) {
  if (typeof document === 'undefined' || document.body?.dataset?.vibeoneRelay !== '1') return;

  let devices = [];
  let remoteProfiles = new Map();
  let loadingIds = new Set();
  let museEnabled = false;
  let refreshInFlight = null;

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

  function deviceHeaderHtml(name, online, isCur) {
    const dot = online ? '#34d399' : '#64748b';
    const badge = isCur
      ? `<span class="text-[9px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-200 border border-blue-500/35 shrink-0">${escapeHtml(t('当前'))}</span>`
      : (!online ? `<span class="text-[9px] px-1.5 py-0.5 rounded-full bg-slate-700/70 text-slate-400 shrink-0">${escapeHtml(t('离线'))}</span>` : '');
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
    return `
      <button type="button" data-remote-binding="${escapeHtml(d.binding_id)}" data-remote-profile="${escapeHtml(p.name)}"
        class="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-left text-[11px] bg-bg/80 hover:bg-card border border-border/50 text-slate-200 transition">
        <span class="min-w-0 truncate flex items-center">
          ${tag}
          <span class="font-medium shrink-0">${escapeHtml(name)}</span>
          <span class="text-[10px] opacity-80 ml-1 truncate">${escapeHtml(sub)}</span>
        </span>
        <span class="text-[10px] shrink-0 text-slate-400">${escapeHtml(t('切换'))}</span>
      </button>`;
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
          ${deviceHeaderHtml(d.name, true, false)}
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

  async function refresh() {
    if (!isReady()) return;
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
        if (others.length && api && global.VibeRelayProfiles) {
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
      } finally {
        refreshInFlight = null;
      }
    })();
    return refreshInFlight;
  }

  const toggleBtn = document.getElementById('btn-profile-toggle');
  if (toggleBtn) toggleBtn.addEventListener('click', () => { refresh(); });
  const refreshBtn = document.getElementById('btn-sidebar-refresh');
  if (refreshBtn) refreshBtn.addEventListener('click', () => { refresh(); });

  global.VibeSidebarWorkspaces = { refresh, syncWorkspaceChrome };
  global.formatRelayProfileHeader = formatHeader;
  global.renderRelayHierarchyProfiles = renderHierarchy;
})(window);
