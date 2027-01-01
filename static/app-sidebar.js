    let _sidebarPointerActive = false;
    let _sidebarRenderDeferred = false;
    let _sidebarPointerTimer = null;
    const _sidebarGroupMeta = new Map();
    const _sidebarSessionMeta = new Map();
    let _sidebarSwitchFn = null;

    const _residentPending = new Set();
    async function toggleResidentDir(cwd) {
      const profile = state.currentProfile;
      const key = JSON.stringify([profile, cwd]);
      if (!profile || state.residentDirs?.profile !== profile || _residentPending.has(key)) return;
      const resident = !state.residentDirs.paths.has(cwd);
      _residentPending.add(key);
      try {
        const res = await apiFetch('/api/sessions/resident-workdir', {
          method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ profile, workdir: cwd, resident }),
        });
        if (!res.ok) throw new Error(String(res.status));
        const data = await res.json();
        if (state.currentProfile !== profile || data.current_profile !== profile) return;
        state.residentDirs = { profile, paths: new Set(data.resident_workdirs) };
        renderSidebarSessions({ force: true });
        showToast(resident ? '已设为常驻目录，不会自动归档' : '已取消常驻，恢复自动归档');
      } catch (_) {
        if (state.currentProfile === profile) showToast('常驻目录设置失败', true);
      } finally {
        _residentPending.delete(key);
        if (state.currentProfile === profile) loadSidebarSessions(true);
      }
    }

    function _releaseSidebarPointerLock() {
      if (_sidebarPointerTimer) {
        clearTimeout(_sidebarPointerTimer);
        _sidebarPointerTimer = null;
      }
      if (!_sidebarPointerActive) return;
      setTimeout(() => {
        _sidebarPointerActive = false;
        if (_sidebarRenderDeferred) {
          _sidebarRenderDeferred = false;
          renderSidebarSessions({ force: true });
        }
      }, 140);
    }

    if (els.sidebarSessions && typeof els.sidebarSessions.addEventListener === 'function') {
      els.sidebarSessions.addEventListener('pointerdown', () => {
        _sidebarPointerActive = true;
        if (_sidebarPointerTimer) clearTimeout(_sidebarPointerTimer);
        _sidebarPointerTimer = setTimeout(() => {
          _sidebarPointerTimer = null;
          _sidebarPointerActive = false;
          if (_sidebarRenderDeferred) {
            _sidebarRenderDeferred = false;
            renderSidebarSessions({ force: true });
          }
        }, 600);
      });
      els.sidebarSessions.addEventListener('click', (e) => {
        const btn = e.target && e.target.closest ? e.target.closest('[data-sb-action]') : null;
        if (!btn || !els.sidebarSessions.contains(btn)) return;
        const action = btn.getAttribute('data-sb-action');
        if (action === 'toggle-dir') {
          const meta = _sidebarGroupMeta.get(btn.getAttribute('data-cwd') || '');
          if (!meta) return;
          if (meta.isCollapsed) {
            state.collapsedDirs.delete(meta.cwd);
            if (state.expandedDirs) state.expandedDirs.add(meta.cwd);
          } else {
            if (state.expandedDirs) state.expandedDirs.delete(meta.cwd);
            state.collapsedDirs.add(meta.cwd);
          }
          renderSidebarSessions({ force: true });
        } else if (action === 'new-in-dir') {
          e.stopPropagation();
          const cwd = btn.getAttribute('data-cwd') || '';
          if (!cwd) return;
          closeSidebar();
          requestNewSession(cwd);
        } else if (action === 'dir-menu-toggle') {
          e.stopPropagation();
          if (typeof toggleSidebarDirMenu === 'function') toggleSidebarDirMenu(btn);
        } else if (action === 'resident-dir') {
          e.stopPropagation();
          if (typeof closeSidebarDirMenus === 'function') closeSidebarDirMenus();
          toggleResidentDir(btn.getAttribute('data-cwd'));
        } else if (action === 'batch-dir') {
          e.stopPropagation();
          if (typeof closeSidebarDirMenus === 'function') closeSidebarDirMenus();
          const cwd = btn.getAttribute('data-cwd') || '';
          if (!cwd) return;
          if (state.batchArchiveDir === cwd) {
            exitBatchArchiveMode();
          } else {
            state.batchArchiveDir = cwd;
            state.batchSelectedIds.clear();
            state.collapsedDirs.delete(cwd);
          }
          renderSidebarSessions();
        } else if (action === 'remove-dir') {
          e.stopPropagation();
          if (typeof closeSidebarDirMenus === 'function') closeSidebarDirMenus();
          const meta = _sidebarGroupMeta.get(btn.getAttribute('data-cwd') || '');
          if (meta) removeSidebarWorkdir(meta.cwd, meta.dirName, meta.count);
        } else if (action === 'open-session') {
          const meta = _sidebarSessionMeta.get(btn.getAttribute('data-sid') || '');
          if (!meta) return;
          if (meta.isBatchDir) {
            if (state.batchSelectedIds.has(meta.session.session_id)) {
              state.batchSelectedIds.delete(meta.session.session_id);
            } else {
              state.batchSelectedIds.add(meta.session.session_id);
            }
            renderSidebarSessions();
            return;
          }
          if (_sidebarSwitchFn) _sidebarSwitchFn(meta.session, meta.isCurrent);
        } else if (action === 'remove-session') {
          e.stopPropagation();
          const meta = _sidebarSessionMeta.get(btn.getAttribute('data-sid') || '');
          if (meta) removeSidebarSession(meta.session.session_id, meta.session.title || '新会话');
        } else if (typeof handleSidebarCollabClick === 'function') handleSidebarCollabClick(action, btn, e);
      });
    }
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('pointerup', _releaseSidebarPointerLock, { passive: true });
      window.addEventListener('pointercancel', _releaseSidebarPointerLock, { passive: true });
    }

    function renderSidebarSessions(opts = {}) {
      if (_sidebarPointerActive && !(opts && opts.force)) {
        _sidebarRenderDeferred = true;
        return;
      }
      const _sidebarRenderStart = typeof performance !== 'undefined' ? performance.now() : Date.now();
      _sidebarRenderDeferred = false;
      updateArchivedBadge();
      if (els.settingsModal && !els.settingsModal.classList.contains('hidden') && state.settingsView === 'archived') {
        renderArchivedSessionsList();
      }
      const rawList = state.sessionsCache || [];
      if (typeof syncSidebarCollabToggle === 'function') syncSidebarCollabToggle();
      if (!rawList.length && state.sessionsLoaded === false) {
        els.sidebarSessions.innerHTML = '<div class="text-slate-500 text-xs text-center py-8">正在加载工作区与会话...</div>';
        return;
      }
      const collabFolderMode = typeof isSidebarCollabFolderMode === 'function' && isSidebarCollabFolderMode();
      const showCollabChildren = !collabFolderMode && (typeof isShowCollabChildrenEnabled === 'function' ? isShowCollabChildrenEnabled() : Boolean(state.showCollaborationChildren));

      // Group sessions by normalized project directory (cwd)
      const isHome = state.viewMode === 'home';
      const currentWorkdirKey = isHome ? '' : normalizeDirKey(state.currentWorkdir);
      const groupMap = new Map();
      const seenSessionIds = new Set();
      const ensureGroup = (cwd) => {
        const norm = normalizeDirKey(cwd) || currentWorkdirKey || '/';
        let grp = groupMap.get(norm);
        if (!grp) {
          const isGeneral = typeof isGeneralWorkdir === 'function' && isGeneralWorkdir(norm);
          grp = {
            cwd: norm,
            dirName: isGeneral ? '通用对话' : basenamePath(norm),
            isGeneral,
            sessions: [],
            latestTs: 0,
            hasCurrent: norm === currentWorkdirKey,
          };
          groupMap.set(norm, grp);
        }
        return grp;
      };

      if (currentWorkdirKey) ensureGroup(currentWorkdirKey);

      const isSessionCurrent = (s) => {
        if (!s || !s.session_id || isHome) return false;
        if (state.currentSessionId) return s.session_id === state.currentSessionId;
        return Boolean(s.isCurrent || s.is_current);
      };

      const addSessionToGroup = (s) => {
        const isCollabChild = Boolean(s && (s.is_collaboration_child || (collabFolderMode && typeof isSidebarCollabChildSession === 'function' && isSidebarCollabChildSession(s.session_id, s.profile || state.currentProfile))));
        if (!s || !s.session_id || seenSessionIds.has(s.session_id) || (isCollabChild && !showCollabChildren)) return;
        seenSessionIds.add(s.session_id);
        const grp = ensureGroup(s.cwd);
        const isCurrent = isSessionCurrent(s);
        if (isCurrent) grp.hasCurrent = true;
        grp.latestTs = Math.max(grp.latestTs, Number(s.updated_at || 0));
        grp.sessions.push({ ...s, isCurrent });
      };

      rawList.forEach(addSessionToGroup);

      const groups = Array.from(groupMap.values());
      groups.sort((a, b) => {
        if (Boolean(a.isGeneral) !== Boolean(b.isGeneral)) return a.isGeneral ? -1 : 1;
        return (b.latestTs || 0) - (a.latestTs || 0) || a.dirName.localeCompare(b.dirName);
      });

      if (state.batchArchiveDir && !groups.some((g) => g.cwd === state.batchArchiveDir && g.sessions.length > 0)) {
        exitBatchArchiveMode();
      }

      const collabFolderView = collabFolderMode && typeof getSidebarCollabFolderView === 'function' ? getSidebarCollabFolderView() : null;
      const hasCollabFolder = Boolean(collabFolderView && collabFolderView.totalUniqueChildren > 0);
      if (!groups.length && !hasCollabFolder) {
        const emptyText = '暂无历史会话';
        els.sidebarSessions.innerHTML = `<div class="text-slate-500 text-xs text-center py-8">${emptyText}</div>`;
        return;
      }

      const dirNameCounts = new Map();
      groups.forEach((g) => {
        dirNameCounts.set(g.dirName, (dirNameCounts.get(g.dirName) || 0) + 1);
      });

      const getSessionActivity = (s) => {
        const isCurrent = isSessionCurrent(s);
        const sessBusy = isCurrent ? Boolean(state.isBusy) : Boolean(s.is_busy);
        const sessPerm = Math.max(
          Number(s.pending_permissions || 0),
          isCurrent ? state.pendingPermissions.size : 0
        );
        return { isCurrent, sessBusy, sessPerm };
      };

      const switchToSidebarSession = (s, isCurrent) => {
        closeSidebar();
        if (!isCurrent) {
          const sent = sendWs({
            type: 'switch_session',
            session_id: s.session_id,
            profile: s.profile || state.currentProfile || '',
            workdir: s.cwd,
            title: s.title,
          });
          if (!sent) return;
          if (typeof enterSessionView === 'function') enterSessionView();
          if (typeof clearLocalSessionUnread === 'function') clearLocalSessionUnread(s.session_id, s.profile || state.currentProfile);
          state.switchingToProfile = ''; state.switchingToSessionId = s.session_id;
          const prevSid = state.currentSessionId;
          if (prevSid && Array.isArray(state.sessionsCache)) {
            const prevEntry = state.sessionsCache.find((x) => x && x.session_id === prevSid);
            if (prevEntry) prevEntry.is_busy = Boolean(state.isBusy);
          }
          if (typeof cacheCurrentSessionView === 'function') cacheCurrentSessionView();
          const restored =
            typeof restoreCachedSessionView === 'function' &&
            restoreCachedSessionView(state.currentProfile, s.session_id);
          if (!restored) {
            state.currentSessionId = s.session_id;
            if (s.cwd) state.currentWorkdir = s.cwd;
            if (typeof showSessionSwitchPlaceholder === 'function') {
              showSessionSwitchPlaceholder(s.title || '会话', s.cwd);
            }
          }
          state.isBusy = Boolean(s.is_busy);
          if (els.busyBadge) els.busyBadge.classList.toggle('hidden', !state.isBusy);
          if (typeof updateComposerActionButton === 'function') updateComposerActionButton();
          if (state.pendingPermissions && typeof state.pendingPermissions.clear === 'function') {
            state.pendingPermissions.clear();
          }
          if (typeof renderPermissions === 'function') renderPermissions();
          if (typeof clearQueuedPrompts === 'function') clearQueuedPrompts();
          renderSidebarSessions({ force: true });
        } else if (!state.isBusy) {
          syncCurrentSession({ silent: false });
        }
      };

      els.sidebarSessions.innerHTML = '';
      _sidebarGroupMeta.clear();
      _sidebarSessionMeta.clear();
      _sidebarSwitchFn = switchToSidebarSession;

      // Pinned "Running / Pending Permission" Quick-Jump Section at the top of sidebar
      renderSidebarRunningSection(groups, dirNameCounts, getSessionActivity, switchToSidebarSession);

      const setSbAttrs = (el, act, key, val) => {
        if (el.setAttribute) {
          el.setAttribute('data-sb-action', act);
          el.setAttribute(key, val);
        }
      };
      const listFrag =
        typeof document.createDocumentFragment === 'function' ? document.createDocumentFragment() : null;
      const mountTarget = listFrag || els.sidebarSessions;

      if (hasCollabFolder && typeof renderSidebarCollabFolder === 'function') renderSidebarCollabFolder(collabFolderView, mountTarget);
      groups.forEach((grp) => {
        const isBatchDir = state.batchArchiveDir === grp.cwd;
        const isCollapsed =
          !isBatchDir &&
          (state.collapsedDirs.has(grp.cwd) ||
            (!grp.hasCurrent && !(state.expandedDirs && state.expandedDirs.has(grp.cwd))));
        _sidebarGroupMeta.set(grp.cwd, {
          cwd: grp.cwd,
          dirName: grp.dirName,
          isCollapsed,
          isBatchDir,
          count: grp.sessions.length,
        });
        const duplicateName = (dirNameCounts.get(grp.dirName) || 0) > 1;
        const pathHint = duplicateName ? parentPathHint(grp.cwd) : '';
        let grpPermCount = 0, grpRunningOnlyCount = 0, grpUnreadCount = 0;
        grp.sessions.forEach((s) => {
          const { isCurrent, sessBusy, sessPerm } = getSessionActivity(s);
          if (sessPerm > 0) grpPermCount += 1;
          else if (sessBusy) grpRunningOnlyCount += 1;
          if (typeof getSessionUnreadCount === 'function') grpUnreadCount += getSessionUnreadCount(s, isCurrent);
        });
        const section = document.createElement('div');
        section.className = 'space-y-0.5';

        // Project Directory Header Row
        const headerRow = document.createElement('div');
        headerRow.className = `group flex items-center justify-between gap-1 px-2 py-1.5 rounded-lg transition ${
          isBatchDir ? 'bg-amber-500/10'
            : isCollapsed && grpPermCount > 0 ? 'bg-amber-500/10 hover:bg-amber-500/15 border border-amber-500/25'
            : isCollapsed && grpRunningOnlyCount > 0 ? 'bg-blue-500/10 hover:bg-blue-500/15 border border-blue-500/25'
            : isCollapsed && grpUnreadCount > 0 ? 'unread-dir-collapsed'
            : 'hover:bg-card/70'
        }`;

        const folderIconColor =
          grpPermCount > 0 ? 'text-amber-400'
            : grpRunningOnlyCount > 0 ? 'text-blue-400'
            : grp.isGeneral ? 'text-sky-400'
            : grp.hasCurrent ? 'text-emerald-400'
            : 'text-slate-400';

        const dirStatusBadges = [
          grpPermCount > 0
            ? `<span class="inline-flex items-center gap-1 text-[10px] px-1.5 py-[1px] rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/35 shrink-0" title="${grpPermCount} 个会话待确认"><span class="w-1.5 h-1.5 rounded-full bg-amber-400 animate-soft-pulse"></span><span>${grpPermCount}</span></span>`
            : '',
          grpRunningOnlyCount > 0
            ? `<span class="inline-flex items-center gap-1 text-[10px] px-1.5 py-[1px] rounded-full bg-blue-500/20 text-blue-300 border border-blue-500/35 shrink-0" title="${grpRunningOnlyCount} 个会话运行中"><span class="w-1.5 h-1.5 rounded-full bg-blue-400 animate-soft-pulse"></span><span>${grpRunningOnlyCount}</span></span>`
            : '',
          typeof buildDirUnreadBadgeHtml === 'function' ? buildDirUnreadBadgeHtml(grpUnreadCount) : '',
        ].join('');

        const toggleBtn = document.createElement('button');
        toggleBtn.type = 'button';
        toggleBtn.className = 'flex-1 min-w-0 flex items-center gap-1.5 text-left';
        toggleBtn.title = grp.isGeneral ? '通用对话（无工作目录）' : grp.cwd;
        setSbAttrs(toggleBtn, 'toggle-dir', 'data-cwd', grp.cwd);
        toggleBtn.innerHTML = `
          <svg class="w-3 h-3 text-slate-500 shrink-0 transition-transform ${isCollapsed ? '-rotate-90' : ''}" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M19.5 8.25l-7.5 7.5-7.5-7.5"/></svg>
          ${typeof getSidebarGroupIconSvg === 'function' ? getSidebarGroupIconSvg(grp, folderIconColor) : `<svg class="w-3.5 h-3.5 shrink-0 ${folderIconColor}" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M2.25 12.75V12A2.25 2.25 0 014.5 9.75h15A2.25 2.25 0 0121.75 12v.75m-8.69-6.44l-2.12-2.12a1.5 1.5 0 00-1.061-.44H4.5A2.25 2.25 0 002.25 6v12a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9a2.25 2.25 0 00-2.25-2.25h-5.379a1.5 1.5 0 01-1.06-.44z"/></svg>`}
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-1.5 min-w-0">
              <span class="text-xs font-semibold ${grp.hasCurrent || grpPermCount > 0 || grpRunningOnlyCount > 0 || grpUnreadCount > 0 ? 'text-slate-100' : 'text-slate-300'} truncate">${escapeHtml(grp.dirName)}</span>
              ${typeof getSidebarResidentBadgeHtml === 'function' ? getSidebarResidentBadgeHtml(grp) : ''}
              ${grp.sessions.length > 0 ? `<span class="text-[10px] text-slate-500 shrink-0">${grp.sessions.length}</span>` : ''}
              ${dirStatusBadges}
            </div>
            ${pathHint ? `<div class="text-[10px] text-slate-500 truncate">${escapeHtml(pathHint)}</div>` : ''}
          </div>
        `;

        const headerActions = document.createElement('div');
        headerActions.className = 'flex items-center gap-0.5 shrink-0';

        const addInDirBtn = document.createElement('button');
        addInDirBtn.type = 'button';
        addInDirBtn.className = 'p-1 rounded-md text-slate-400 hover:text-white hover:bg-blue-600/80 active:scale-95 transition';
        addInDirBtn.title = grp.isGeneral ? '新建通用对话' : `在 ${grp.dirName} 新建会话`;
        setSbAttrs(addInDirBtn, 'new-in-dir', 'data-cwd', grp.cwd);
        addInDirBtn.innerHTML = '<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2.3" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v15m7.5-7.5h-15"/></svg>';
        headerActions.appendChild(addInDirBtn);

        const dirMenuWrap = typeof createSidebarDirMenu === 'function' ? createSidebarDirMenu(grp, isBatchDir, setSbAttrs) : null;
        if (dirMenuWrap) headerActions.appendChild(dirMenuWrap);

        headerRow.appendChild(toggleBtn);
        headerRow.appendChild(headerActions);
        section.appendChild(headerRow);

        if (isBatchDir) {
          renderSidebarBatchToolbar(grp, section);
        }

        if (!isCollapsed) {
          const listWrap = document.createElement('div');
          listWrap.className = 'pl-3 space-y-0.5';

          if (!grp.sessions.length) {
            const emptyHint = document.createElement('div');
            emptyHint.className = 'px-2.5 py-1 text-[11px] text-slate-500';
            emptyHint.textContent = '暂无会话，点击右侧 + 新建';
            listWrap.appendChild(emptyHint);
          }

          grp.sessions.forEach((s) => {
            const isCurrent = isSessionCurrent(s);
            const isSelected = isBatchDir && state.batchSelectedIds.has(s.session_id);
            _sidebarSessionMeta.set(s.session_id, { session: s, isCurrent, isBatchDir });
            const rowWrap = document.createElement('div');
            if (s.is_collaboration_child && rowWrap.setAttribute) rowWrap.setAttribute('data-collab-child', '1');
            rowWrap.className = `group/sess rounded-xl transition flex items-center gap-1 pr-1 ${
              isSelected
                ? 'bg-amber-500/15 border border-amber-500/45 text-white'
                : isCurrent
                ? 'bg-blue-600/20 border border-blue-500/45 text-white'
                : 'border border-transparent hover:bg-card text-slate-300'
            }`;

            const itemBtn = document.createElement('button');
            itemBtn.type = 'button';
            itemBtn.className = 'flex-1 min-w-0 text-left px-2.5 py-2 active:scale-[0.99]';
            setSbAttrs(itemBtn, 'open-session', 'data-sid', s.session_id);
            const rel = formatRelativeTime(s.updated_at);
            const { sessBusy, sessPerm } = getSessionActivity(s);
            const sessUnread = typeof getSessionUnreadCount === 'function' ? getSessionUnreadCount(s, isCurrent) : 0;
            const leftIndicator = isBatchDir
              ? `<span class="w-4 h-4 rounded-md border flex items-center justify-center shrink-0 transition ${isSelected ? 'bg-amber-500 border-amber-400 text-slate-950' : 'border-slate-600 bg-bg/80 text-transparent'}"><svg class="w-3 h-3" fill="none" stroke="currentColor" stroke-width="3" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l6 6 9-13.5"/></svg></span>`
              : sessPerm > 0 ? '<span class="w-1.5 h-1.5 rounded-full shrink-0 bg-amber-400 animate-soft-pulse"></span>'
              : sessBusy ? '<span class="w-1.5 h-1.5 rounded-full shrink-0 bg-blue-400 animate-soft-pulse"></span>'
              : isCurrent ? '<span class="w-1.5 h-1.5 rounded-full shrink-0 bg-emerald-400"></span>'
              : sessUnread > 0 ? '<span class="w-1.5 h-1.5 rounded-full shrink-0 bg-rose-500"></span>'
              : '<span class="w-1.5 h-1.5 rounded-full shrink-0 bg-slate-600/70"></span>';
            const unreadPill = typeof buildSessionUnreadBadgeHtml === 'function' ? buildSessionUnreadBadgeHtml(sessUnread) : '';
            const rightBadge = sessPerm > 0
              ? `<span class="inline-flex items-center gap-1 shrink-0">${unreadPill}<span class="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/35">待确认</span></span>`
              : sessBusy
              ? `<span class="inline-flex items-center gap-1 shrink-0">${unreadPill}<span class="text-[10px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-300 border border-blue-500/35">运行中</span></span>`
              : unreadPill
              ? `<span class="inline-flex items-center gap-1.5 shrink-0">${rel ? `<span class="text-[10px] text-slate-500">${escapeHtml(rel)}</span>` : ''}${unreadPill}</span>`
              : (rel ? `<span class="text-[10px] text-slate-500 shrink-0">${escapeHtml(rel)}</span>` : '');
            const childPill = s.is_collaboration_child
              ? `<span class="text-[9px] px-1 py-[0.5px] rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/35 shrink-0" data-i18n-skip="1">${typeof _isEnUiLang === 'function' && _isEnUiLang() ? 'Sub' : '子会话'}</span>`
              : '';
            itemBtn.innerHTML = `
              <div class="flex items-center justify-between gap-2 min-w-0">
                <div class="flex items-center gap-1.5 min-w-0 flex-1">
                  ${leftIndicator}
                  ${childPill}
                  <span class="text-xs ${isCurrent || isSelected || sessUnread > 0 ? 'font-medium text-white' : 'text-slate-300'} truncate">${escapeHtml(s.title || '新会话')}</span>
                </div>
                ${rightBadge}
              </div>
            `;

            rowWrap.appendChild(itemBtn);

            if (!isBatchDir) {
              const delBtn = document.createElement('button');
              delBtn.type = 'button';
              delBtn.className = 'p-1.5 rounded-lg text-slate-500 hover:text-rose-300 hover:bg-rose-950/60 active:scale-95 transition shrink-0';
              delBtn.title = '从侧边栏移除此会话';
              setSbAttrs(delBtn, 'remove-session', 'data-sid', s.session_id);
              delBtn.innerHTML = '<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>';
              rowWrap.appendChild(delBtn);
            }

            listWrap.appendChild(rowWrap);
          });
          section.appendChild(listWrap);
        }

        mountTarget.appendChild(section);
      });
      if (listFrag) els.sidebarSessions.appendChild(listFrag);
      if (typeof VibeTelemetry !== 'undefined') {
        const durMs = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - _sidebarRenderStart;
        if (durMs >= 40) {
          VibeTelemetry.recordSpan('render_sidebar', durMs, { sessions: rawList.length, groups: groups.length }, { cat: 'perf', warnMs: 40, slowEvent: 'slow_render' });
        }
      }
    }

