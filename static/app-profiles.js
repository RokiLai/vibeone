    // Keep server identifiers intact for requests, session caches and unread counts.
    function profileDisplayName(name) {
      return name === 'default' ? 'agy' : (name || '未登录');
    }

    function profileDisplayMessage(message) {
      return String(message || '').replace(/(账号[ 「])default(?=[ 」]|\.\.\.|$)/g, '$1agy');
    }

    function renderProfileHeader() {
      const lbl = $('profile-current-label');
      if (!lbl) return;
      const name = state.currentProfile;
      const unknown = !name || (name === 'default' && !state.currentProfileEmail &&
        !(state.profiles || []).some((p) => p.name === 'default' || p.name === 'agy'));
      const label = profileDisplayName(name);
      const baseText = unknown ? '未登录' : state.currentProfileEmail
        ? `${label} · ${state.currentProfileEmail}` : `账号: ${label}`;
      const relayText = typeof window !== 'undefined' && typeof window.formatRelayProfileHeader === 'function'
        ? window.formatRelayProfileHeader(unknown ? '' : label)
        : null;
      lbl.textContent = relayText || baseText;
      if (typeof renderProfileToggleUnreadBadge === 'function') renderProfileToggleUnreadBadge();
    }

    function renderProfileList() {
      const box = $('profile-list');
      if (!box) return;
      const list = (Array.isArray(state.profiles) ? state.profiles : [])
        .filter((p) => p && p.name !== 'muse' && p.backend !== 'muse');
      const curProfile =
        state.currentProfile === 'default' && !list.some((item) => item && item.name === 'default')
          ? 'agy'
          : state.currentProfile;
      const rows = list
        .map((p) => {
          const isCur = curProfile ? p.name === curProfile : Boolean(p.is_current);
          const logged = Boolean(p.logged_in);
          const isSwitching = state.switchingProfile === p.name;
          const isReloading = state.reloadingProfile === p.name;
          const isDeleting = state.deletingProfile === p.name;
          const isMuse = p.backend === 'muse';
          const canDelete = p.deletable !== false && !isMuse;
          const sub = isMuse ? '远程记忆与工具' : (logged ? (p.email || '已登录') : '未登录（点击登录）');
          const engineTag = p.backend === 'codex'
            ? '<span class="mr-1.5 w-[32px] text-center py-[1px] rounded bg-emerald-500/20 text-emerald-300 text-[9px] border border-emerald-500/30 shrink-0">Codex</span>'
            : isMuse
            ? '<span class="mr-1.5 w-[32px] text-center py-[1px] rounded bg-fuchsia-500/20 text-fuchsia-300 text-[9px] border border-fuchsia-500/30 shrink-0">Muse</span>'
            : '<span class="mr-1.5 w-[32px] text-center py-[1px] rounded bg-blue-500/20 text-blue-300 text-[9px] border border-blue-500/30 shrink-0">Agy</span>';
          const busyTag = p.busy_count > 0 ? '<span class="px-1 rounded bg-indigo-500/25 text-indigo-300 text-[9px]">运行中</span>' : '';
          const unreadTag = typeof buildProfileUnreadBadgeHtml === 'function' ? buildProfileUnreadBadgeHtml(p.unread_count) : '';
          let rightLabel = '去登录';
          let rightClass = 'text-amber-300';
          if (isDeleting) {
            rightLabel = '删除中...';
            rightClass = 'text-rose-300 animate-pulse';
          } else if (isReloading) {
            rightLabel = '重载中...';
            rightClass = 'text-blue-300 animate-pulse';
          } else if (isSwitching) {
            rightLabel = '切换中...';
            rightClass = 'text-amber-300 animate-pulse';
          } else if (isCur) {
            rightLabel = '✓';
            rightClass = 'text-emerald-300 text-[13px]';
          } else if (logged) {
            rightLabel = '';
          }
          const disableRow = Boolean(state.switchingProfile || state.reloadingProfile || state.deletingProfile);
          const isMenuOpen = state.openProfileMenu === p.name;
          const menuHtml = !isMuse
            ? `<div class="relative shrink-0" data-profile-menu-wrap="${escapeHtml(p.name)}">
                <button
                  type="button"
                  data-profile-action="menu"
                  data-profile-name="${escapeHtml(p.name)}"
                  aria-haspopup="menu"
                  aria-expanded="${isMenuOpen ? 'true' : 'false'}"
                  ${disableRow ? 'disabled' : ''}
                  title="更多操作"
                  class="p-1 rounded-lg border ${
                    isMenuOpen
                      ? 'border-blue-500/50 bg-card text-slate-200'
                      : 'border-border/50 bg-bg/80 hover:bg-card text-slate-400 hover:text-slate-200'
                  } active:scale-95 transition shrink-0 disabled:opacity-50"
                >
                  ${
                    isReloading
                      ? '<svg class="w-3.5 h-3.5 animate-spin text-blue-300" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99"/></svg>'
                      : '<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM12.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0zM18.75 12a.75.75 0 11-1.5 0 .75.75 0 011.5 0z"/></svg>'
                  }
                </button>
                ${
                  isMenuOpen
                    ? `<div role="menu" style="min-width:132px;width:max-content" class="absolute right-0 top-full mt-1 z-50 py-1 rounded-xl border border-border/80 bg-card shadow-xl">
                        <button
                          type="button"
                          role="menuitem"
                          data-profile-action="login"
                          data-profile-name="${escapeHtml(p.name)}"
                          data-profile-backend="${escapeHtml(p.backend || 'agy')}"
                          data-logged-in="${logged ? '1' : '0'}"
                          class="w-full px-3 py-1.5 text-left text-[11px] whitespace-nowrap text-slate-200 hover:bg-bg/80 flex items-center gap-2 transition"
                        >
                          <svg class="w-3.5 h-3.5 text-amber-300 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M15.75 5.25a3 3 0 013 3m3 0a6 6 0 01-7.029 5.912c-.563-.097-1.159.026-1.563.43L10.5 17.25H8.25v2.25H6v2.25H2.25v-2.818c0-.597.237-1.17.659-1.591l6.499-6.499c.404-.404.527-1 .43-1.563A6 6 0 1121.75 8.25z"/></svg>
                          <span>${logged ? '重新登录' : '立即登录'}</span>
                        </button>
                        ${
                          logged
                            ? `<button
                                type="button"
                                role="menuitem"
                                data-profile-action="reload"
                                data-profile-name="${escapeHtml(p.name)}"
                                class="w-full px-3 py-1.5 text-left text-[11px] whitespace-nowrap text-slate-200 hover:bg-bg/80 flex items-center gap-2 transition"
                              >
                                <svg class="w-3.5 h-3.5 text-blue-300 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99"/></svg>
                                <span>热重载</span>
                              </button>`
                            : ''
                        }
                        ${
                          canDelete
                            ? `<div class="my-1 border-t border-border/50"></div>
                              <button
                                type="button"
                                role="menuitem"
                                data-profile-action="delete"
                                data-profile-name="${escapeHtml(p.name)}"
                                class="w-full px-3 py-1.5 text-left text-[11px] whitespace-nowrap text-rose-300 hover:bg-rose-950/60 flex items-center gap-2 transition"
                              >
                                <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0"/></svg>
                                <span>删除账号</span>
                              </button>`
                            : ''
                        }
                      </div>`
                    : ''
                }
              </div>`
            : '';
          return `
            <div class="flex items-center gap-1">
              <button
                type="button"
                data-profile-name="${escapeHtml(p.name)}"
                data-profile-backend="${escapeHtml(p.backend || 'agy')}"
                data-logged-in="${logged ? '1' : '0'}"
                ${disableRow ? 'disabled' : ''}
                class="flex-1 min-w-0 flex items-center justify-between gap-2 px-2.5 py-1 rounded-lg text-left text-[11px] transition ${
                  isCur
                    ? 'bg-blue-600/25 border border-blue-500/45 text-blue-100'
                    : logged
                    ? 'bg-bg/80 hover:bg-card border border-border/50 text-slate-200 disabled:opacity-60'
                    : 'bg-bg/50 hover:bg-card/70 border border-amber-500/30 text-slate-300'
                }"
              >
                <span class="min-w-0 flex-1 flex items-center">
                  ${engineTag}
                  <span class="min-w-0 flex items-baseline gap-1.5">
                    <span class="font-medium shrink-0">${escapeHtml(profileDisplayName(p.name))}${unreadTag}</span>
                    <span class="text-[10px] opacity-60 truncate">${escapeHtml(sub)}</span>
                  </span>
                </span>
                <span class="flex items-center gap-1 shrink-0 ml-auto">${busyTag}<span class="text-[10px] shrink-0 ${rightClass}">${rightLabel}</span></span>
              </button>
              ${menuHtml}
            </div>`;
        })
        .join('');

      const addOpen = state.openProfileMenu === '__add__';
      const plusSvg = (c) => `<svg class="${c} shrink-0" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v15m7.5-7.5h-15"/></svg>`;
      const addItem = (action, cls, label) => `<button type="button" role="menuitem" data-profile-action="${action}" class="w-full px-3 py-1.5 text-left text-[11px] whitespace-nowrap ${cls} hover:bg-bg/80 flex items-center gap-2 transition">${plusSvg('w-3 h-3')}<span>${label}</span></button>`;
      const addBtn = `
        <div class="relative shrink-0" data-profile-menu-wrap="__add__">
          <button type="button" data-profile-action="menu" data-profile-name="__add__" aria-haspopup="menu" aria-expanded="${addOpen ? 'true' : 'false'}" title="新增账号"
            class="p-1 rounded-lg border ${addOpen ? 'border-blue-500/50 bg-card text-slate-200' : 'border-transparent hover:bg-card text-slate-400 hover:text-slate-200'} active:scale-95 transition">${plusSvg('w-3.5 h-3.5')}</button>
          ${addOpen ? `<div role="menu" style="min-width:132px;width:max-content" class="absolute right-0 top-full mt-1 z-50 py-1 rounded-xl border border-border/80 bg-card shadow-xl">${addItem('create-agy', 'text-blue-300', '新增 AGY')}${addItem('create-codex', 'text-emerald-300', '新增 Codex')}</div>` : ''}
        </div>`;

      if (typeof window !== 'undefined' && typeof window.renderRelayHierarchyProfiles === 'function'
          && window.renderRelayHierarchyProfiles(box, rows, addBtn)) {
        return;
      }
      box.innerHTML = (rows || '<div class="text-[11px] text-slate-500 px-2 py-1">未检测到可用账号配置</div>') + '<div class="flex justify-end">' + addBtn + '</div>';
    }

    let _profilesLoadInFlight = null;
    let _profilesLoadProfile = '';
    async function loadProfiles() {
      const reqProfile = state.currentProfile || '';
      if (_profilesLoadInFlight && _profilesLoadProfile === reqProfile) return _profilesLoadInFlight;
      _profilesLoadProfile = reqProfile;
      const promise = (async () => {
        try {
          const qs = reqProfile && reqProfile !== 'muse' ? `?profile=${encodeURIComponent(reqProfile)}` : '';
          const res = await apiFetch(`/api/profiles${qs}`, { credentials: 'same-origin' });
          let list = [];
          let serverCur = '';
          if (res && res.ok) {
            const data = await res.json();
            list = Array.isArray(data.profiles) ? data.profiles : [];
            serverCur = data.current_profile || '';
          }
          if (!state.currentProfile && serverCur) state.currentProfile = serverCur;
          const activeName = state.currentProfile || serverCur;
          if (activeName) {
            const hasExact = list.some((p) => p && p.name === activeName);
            const normalizedActive = activeName === 'default' && !hasExact ? 'agy' : activeName;
            list.forEach((p) => {
              if (p) p.is_current = p.name === normalizedActive;
            });
          }
          state.profiles = list;
          const curObj = list.find((p) => p.is_current);
          if (curObj) state.currentProfileEmail = curObj.email || '';
          renderProfileHeader();
          renderProfileList();
        } catch {}
        finally {
          if (_profilesLoadInFlight === promise) {
            _profilesLoadInFlight = null;
            _profilesLoadProfile = '';
          }
        }
      })();
      _profilesLoadInFlight = promise;
      return promise;
    }

    function _snapshotCurrentProfileCache() {
      const prevProfile = state.currentProfile || '';
      const prevSid = state.currentSessionId || '';
      if (prevProfile && prevSid && state.lastSessionByProfile) {
        state.lastSessionByProfile.set(prevProfile, prevSid);
      }
      if (prevProfile && Array.isArray(state.sessionsCache)) {
        if (prevSid) {
          const prevEntry = state.sessionsCache.find((x) => x && x.session_id === prevSid);
          if (prevEntry) prevEntry.is_busy = Boolean(state.isBusy);
        }
        if (state.sessionsByProfile) {
          state.sessionsByProfile.set(prevProfile, {
            sessions: state.sessionsCache,
            archived: state.archivedSessionsCache || [],
          });
        }
      }
      if (typeof cacheCurrentSessionView === 'function') {
        cacheCurrentSessionView();
      }
    }

    function _applyOptimisticProfileView(targetName, targetEmail) {
      state.currentProfile = targetName;
      state.currentProfileEmail = targetEmail || '';
      if (Array.isArray(state.profiles)) {
        state.profiles.forEach((p) => {
          if (p) p.is_current = p.name === targetName;
        });
      }
      const cachedList = state.sessionsByProfile ? state.sessionsByProfile.get(targetName) : null;
      state.sessionsLoaded = Boolean(cachedList);
      state.sessionsCache = cachedList ? cachedList.sessions : [];
      state.archivedSessionsCache = cachedList ? cachedList.archived : [];
      const savedView = typeof getSavedProfileView === 'function' ? getSavedProfileView(targetName) : null;
      const cachedSid = savedView ? (savedView.mode === 'session' ? savedView.session_id : '') : (state.lastSessionByProfile ? state.lastSessionByProfile.get(targetName) : '');
      const restored = Boolean(
        cachedSid &&
        typeof restoreCachedSessionView === 'function' &&
        restoreCachedSessionView(targetName, cachedSid)
      );
      if (savedView && !cachedSid) {
        state.viewMode = 'home'; state.currentSessionId = ''; state.currentWorkdir = ''; state.isBusy = false;
        if (typeof resetChatCanvasForHome === 'function') resetChatCanvasForHome();
        if (typeof applyHomeViewChrome === 'function') applyHomeViewChrome(true);
      } else if (restored) {
        if (typeof enterSessionView === 'function') enterSessionView();
        const cachedEntry = (state.sessionsCache || []).find((x) => x && x.session_id === cachedSid);
        state.isBusy = Boolean(cachedEntry && cachedEntry.is_busy);
      } else {
        if (savedView && typeof enterSessionView === 'function') enterSessionView();
        state.currentSessionId = cachedSid || '';
        state.isBusy = false;
        if (typeof showSessionSwitchPlaceholder === 'function') showSessionSwitchPlaceholder(targetName, '');
      }
      if (els.busyBadge) els.busyBadge.classList.toggle('hidden', !state.isBusy);
      if (typeof updateComposerActionButton === 'function') updateComposerActionButton();
      if (state.pendingPermissions && typeof state.pendingPermissions.clear === 'function') {
        state.pendingPermissions.clear();
      }
      if (typeof renderPermissions === 'function') renderPermissions();
      if (typeof clearQueuedPrompts === 'function') clearQueuedPrompts();
      persistCurrentView();
      renderProfileHeader();
      renderProfileList();
      renderSidebarSessions({ force: true });
    }

    async function switchProfile(name, force = false) {
      if (!name || name === state.currentProfile || state.switchingProfile) return;
      const targetInfo = (state.profiles || []).find((p) => p.name === name);
      if (
        typeof VibeRelayMuse !== 'undefined' &&
        VibeRelayMuse.isRelayMode() &&
        (name === 'muse' || state.currentProfile === 'muse')
      ) {
        _snapshotCurrentProfileCache();
        _applyOptimisticProfileView(name, (targetInfo && targetInfo.email) || (name === 'muse' ? '云端常驻' : ''));
        forceReconnectWs('muse_cloud_switch');
        loadSidebarSessions(true);
        loadProfiles();
        showToast(`已切换账号: ${profileDisplayName(name)}`);
        return;
      }
      const canHotWsSwitch = Boolean(
        !force &&
        targetInfo &&
        targetInfo.warm &&
        state.ws &&
        state.ws.readyState === WebSocket.OPEN
      );
      if (canHotWsSwitch) {
        _snapshotCurrentProfileCache();
        _applyOptimisticProfileView(name, targetInfo.email || '');
        const targetSid = typeof getSavedProfileView === 'function' ? (getSavedProfileView(name).session_id || '') : '';
        const wsPayload = typeof buildSwitchProfileWsPayload === 'function' ? buildSwitchProfileWsPayload(name, targetSid) : { type: 'switch_profile', profile: name };
        if (sendWs(wsPayload)) { state.switchingToProfile = name; state.switchingToSessionId = targetSid; state.switchingToView = targetSid ? 'session' : 'home'; }
        else { state.switchingToProfile = ''; state.switchingToSessionId = ''; state.switchingToView = ''; state.pendingSessionOpen = false; }
        loadSidebarSessions(true);
        loadProfiles();
        showToast(`已切换账号: ${profileDisplayName(name)}`);
        return;
      }

      state.switchingProfile = name;
      renderProfileList();
      if (!targetInfo || !targetInfo.warm) {
        showToast(`首次启动账号 ${profileDisplayName(name)}，请稍候...`);
      }
      try {
        const res = await apiFetch('/api/profile/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({ profile: name, force, scope: 'client' }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        _snapshotCurrentProfileCache();
        const nextProfile = data.profile || name;
        if (typeof getSavedProfileView !== 'function' && data.session_id && state.lastSessionByProfile) {
          state.lastSessionByProfile.set(nextProfile, data.session_id);
        }
        state.switchingProfile = '';
        _applyOptimisticProfileView(nextProfile, data.email || '');
        const targetSid = typeof getSavedProfileView === 'function' ? (getSavedProfileView(state.currentProfile).session_id || '') : '';
        const wsPayload = typeof buildSwitchProfileWsPayload === 'function' ? buildSwitchProfileWsPayload(state.currentProfile, targetSid) : { type: 'switch_profile', profile: state.currentProfile };
        if (sendWs(wsPayload)) { state.switchingToProfile = state.currentProfile; state.switchingToSessionId = targetSid; state.switchingToView = targetSid ? 'session' : 'home'; }
        else { state.switchingToProfile = ''; state.switchingToSessionId = ''; state.switchingToView = ''; state.pendingSessionOpen = false; }
        loadSidebarSessions(true);
        await loadProfiles();
        showToast(`已切换账号: ${profileDisplayName(state.currentProfile)}`);
      } catch (err) {
        state.switchingProfile = '';
        renderProfileList();
        showToast(profileDisplayMessage(err.message || String(err)));
      }
    }

    async function reloadProfile(name, force = false) {
      if (!name || state.reloadingProfile) return;
      state.reloadingProfile = name;
      renderProfileList();
      showToast(`正在热重载账号 ${profileDisplayName(name)}...`);
      try {
        const res = await apiFetch('/api/profile/reload', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({ profile: name, force }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 409 && data.needs_confirm && !force) {
          state.reloadingProfile = '';
          renderProfileList();
          const ok = window.confirm(profileDisplayMessage(data.detail) || `账号 ${profileDisplayName(name)} 有任务正在运行，确定强制重载吗？`);
          if (ok) await reloadProfile(name, true);
          return;
        }
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        state.reloadingProfile = '';
        await loadProfiles();
        showToast(`账号 ${profileDisplayName(name)} 热重载成功`);
      } catch (err) {
        state.reloadingProfile = '';
        renderProfileList();
        showToast(profileDisplayMessage(err.message || String(err)), true);
      }
    }

    async function deleteProfile(name, force = false) {
      if (!name || state.deletingProfile) return;
      const targetInfo = (state.profiles || []).find((p) => p && p.name === name);
      const isIsolated = !targetInfo || targetInfo.isolated !== false;
      if (!force) {
        const confirmMsg = isIsolated
          ? `确定删除账号「${profileDisplayName(name)}」吗？\n将移除其独立配置目录与登录凭证（不影响其他账号及本地项目文件）。`
          : `确定从账号列表移除账号「${profileDisplayName(name)}」吗？\n将停止该账号并从列表隐藏（不会删除本机默认配置与本地项目文件）。`;
        const ok = window.confirm(confirmMsg);
        if (!ok) return;
      }
      const isCurClient = name === state.currentProfile || (state.currentProfile === 'default' && name === 'agy');
      state.deletingProfile = name;
      renderProfileList();
      try {
        const res = await apiFetch('/api/profile/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({ profile: name, force }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 409 && data.needs_confirm && !force) {
          state.deletingProfile = '';
          renderProfileList();
          const okForce = window.confirm(profileDisplayMessage(data.detail) || `账号 ${profileDisplayName(name)} 有任务正在运行，确定强制删除吗？`);
          if (okForce) await deleteProfile(name, true);
          return;
        }
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (state.sessionsByProfile) state.sessionsByProfile.delete(name);
        if (state.lastSessionByProfile) state.lastSessionByProfile.delete(name);
        state.deletingProfile = '';
        if (isCurClient) {
          const nextProfile = data.current_profile || '';
          const nextEmail = data.current_email || '';
          if (nextProfile) {
            _applyOptimisticProfileView(nextProfile, nextEmail);
            const wsPayload = typeof buildSwitchProfileWsPayload === 'function' ? buildSwitchProfileWsPayload(nextProfile, '') : { type: 'switch_profile', profile: nextProfile };
            if (sendWs(wsPayload)) { state.switchingToProfile = nextProfile; state.switchingToSessionId = ''; state.switchingToView = 'home'; state.pendingSessionOpen = false; }
            else { state.switchingToProfile = ''; state.switchingToView = ''; }
            loadSidebarSessions(true);
          } else {
            state.currentProfile = 'default';
            state.currentProfileEmail = '';
            state.currentSessionId = '';
            state.sessionsCache = [];
            state.archivedSessionsCache = [];
            state.isBusy = false;
            persistCurrentView();
            renderSidebarSessions({ force: true });
          }
        }
        await loadProfiles();
        showToast(`已删除账号: ${profileDisplayName(name)}`);
      } catch (err) {
        state.deletingProfile = '';
        renderProfileList();
        showToast(profileDisplayMessage(err.message || String(err)), true);
      }
    }

    const profileLoginState = {
      flowId: '',
      profile: '',
      backend: 'agy',
      createIfMissing: false,
      logoutFirst: false,
      pollTimer: null,
      authUrl: '',
      userCode: '',
      status: '',
    };

