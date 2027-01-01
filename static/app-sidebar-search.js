    // =========================================================================
    // Sidebar Project-Grouped Sessions Tree (Remote Control Style)
    // =========================================================================
    const _collabChildMetaByProfile = new Map();

    function _isEnUiLang() {
      return typeof window !== 'undefined' && typeof window.getVibeOneLang === 'function' && window.getVibeOneLang() === 'en';
    }

    function isShowCollabChildrenEnabled() {
      return Boolean(state.showCollaborationChildren);
    }

    function _recordCollabChildMeta(data) {
      if (!data || typeof data !== 'object') return;
      const prof = String(data.current_profile || state.currentProfile || '');
      if (data.collaboration_child_count !== undefined || data.archived_collaboration_child_count !== undefined) {
        _collabChildMetaByProfile.set(prof, {
          active: Number(data.collaboration_child_count || 0),
          archived: Number(data.archived_collaboration_child_count || 0),
        });
      }
    }

    function getSidebarCollabChildCount() {
      const prof = String(state.currentProfile || '');
      const meta = _collabChildMetaByProfile.get(prof);
      const cachedCount = (state.sessionsCache || []).filter((s) => s && s.is_collaboration_child).length;
      return Math.max(meta ? Number(meta.active || 0) : 0, cachedCount);
    }

    function syncSidebarCollabToggle() {
      const parent = typeof document !== 'undefined' && document.getElementById?.('sidebar-actions-section');
      if (!parent || typeof document === 'undefined' || typeof document.createElement !== 'function') return;
      let btn = typeof document.getElementById === 'function' ? document.getElementById('btn-sidebar-collab-children') : null;
      if (typeof isSidebarCollabFolderMode === 'function' && isSidebarCollabFolderMode()) {
        if (btn) {
          btn.className = 'hidden';
          btn.setAttribute('aria-pressed', 'false');
        }
        return;
      }
      if (!btn) {
        btn = document.createElement('button');
        btn.id = 'btn-sidebar-collab-children';
        btn.type = 'button';
        btn.setAttribute('data-sb-action', 'toggle-collab-children');
        btn.setAttribute('data-i18n-skip', '1');
        btn.addEventListener('click', () => setShowCollabChildren(!isShowCollabChildrenEnabled()));
        parent.appendChild(btn);
      }
      const showing = isShowCollabChildrenEnabled();
      const count = getSidebarCollabChildCount();
      if (!showing && count <= 0) {
        btn.className = 'hidden';
        btn.setAttribute('aria-pressed', 'false');
        return;
      }
      const en = _isEnUiLang();
      const countSuffix = count > 0 ? ` (${count})` : '';
      const label = en ? `Collab sub-sessions${countSuffix}` : `协作子会话${countSuffix}`;
      const actionText = showing ? (en ? 'Hide' : '隐藏') : (en ? 'Show' : '显示');
      btn.setAttribute('aria-pressed', showing ? 'true' : 'false');
      btn.title = showing
        ? (en ? 'Hide collaboration child sessions from sidebar' : '从侧边栏中隐藏协作子会话')
        : (en ? 'Show collaboration child sessions in sidebar' : '在侧边栏中显示协作子会话');
      btn.className = `w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-xl border text-[11px] transition active:scale-[0.99] ${
        showing ? 'border-blue-500/45 bg-blue-600/15 hover:bg-blue-600/20 text-blue-200' : 'border-border/70 bg-bg/70 hover:bg-card text-slate-400 hover:text-slate-200'
      }`;
      btn.innerHTML = `<span class="flex items-center gap-1.5 min-w-0"><span class="w-1.5 h-1.5 rounded-full shrink-0 ${showing ? 'bg-blue-400' : 'bg-slate-500'}"></span><span class="truncate">${escapeHtml(label)}</span></span><span class="px-1.5 py-0.5 rounded-md text-[10px] shrink-0 ${showing ? 'bg-blue-500/25 text-blue-100' : 'bg-card text-slate-300 border border-border/60'}">${actionText}</span>`;
    }

    function setShowCollabChildren(show) {
      state.showCollaborationChildren = Boolean(show);
      syncSidebarCollabToggle();
      if (typeof renderSidebarSessions === 'function') renderSidebarSessions({ force: true });
      if (typeof loadSidebarSessions === 'function') loadSidebarSessions(true);
      if (els.settingsModal && !els.settingsModal.classList.contains('hidden') && state.settingsView === 'archived') {
        renderArchivedSessionsList();
      }
    }

    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      const refreshLangUi = () => {
        setTimeout(() => {
          syncSidebarCollabToggle();
          if (typeof renderSidebarSessions === 'function' && state.sessionsLoaded) renderSidebarSessions({ force: true });
        }, 0);
      };
      document.addEventListener('click', (e) => {
        if (e.target && e.target.closest && e.target.closest('[data-lang-choice]')) refreshLangUi();
      });
      if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
        window.addEventListener('vibeone:langchange', refreshLangUi);
      }
    }

    function exitBatchArchiveMode() {
      state.batchArchiveDir = null;
      state.batchSelectedIds.clear();
    }

    function updateArchivedBadge() {
      const showChildren = isShowCollabChildrenEnabled();
      const archivedCount = (state.archivedSessionsCache || []).filter(
        (s) => s && (showChildren || !s.is_collaboration_child)
      ).length;
      if (els.settingsArchivedCount) {
        els.settingsArchivedCount.textContent = String(archivedCount);
        els.settingsArchivedCount.className = archivedCount > 0
          ? 'text-[11px] px-1.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/30'
          : 'text-[11px] px-1.5 py-0.5 rounded-full bg-card border border-border text-slate-400';
      }
    }

    function renderArchivedSessionsList() {
      updateArchivedBadge();
      if (!els.settingsArchivedList) return;
      const showChildren = isShowCollabChildrenEnabled();
      const rawList = state.archivedSessionsCache || [];
      const groupMap = new Map();
      const seenIds = new Set();
      const addArchived = (s) => {
        if (!s || !s.session_id || seenIds.has(s.session_id) || (s.is_collaboration_child && !showChildren)) return;
        seenIds.add(s.session_id);
        const norm = normalizeDirKey(s.cwd) || '/';
        let grp = groupMap.get(norm);
        if (!grp) {
          grp = { cwd: norm, dirName: basenamePath(norm), sessions: [], latestTs: 0 };
          groupMap.set(norm, grp);
        }
        const tsVal = Number(s.archived_at || s.updated_at || 0);
        grp.latestTs = Math.max(grp.latestTs, tsVal);
        grp.sessions.push(s);
      };
      rawList.forEach(addArchived);
      const groups = Array.from(groupMap.values());
      groups.sort((a, b) => {
        const diff = (b.latestTs || 0) - (a.latestTs || 0);
        if (diff !== 0) return diff;
        return a.dirName.localeCompare(b.dirName);
      });

      const archivedMeta = _collabChildMetaByProfile.get(String(state.currentProfile || ''));
      const archivedChildCount = Math.max(
        archivedMeta ? Number(archivedMeta.archived || 0) : 0,
        (state.archivedSessionsCache || []).filter((s) => s && s.is_collaboration_child).length,
      );
      const appendArchivedCollabToggle = () => {
        if (!showChildren && archivedChildCount <= 0) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.setAttribute('data-sb-action', 'toggle-collab-children');
        btn.setAttribute('data-i18n-skip', '1');
        btn.setAttribute('aria-pressed', showChildren ? 'true' : 'false');
        const en = _isEnUiLang();
        btn.className = 'w-full px-2.5 py-1.5 rounded-xl border border-border/70 bg-bg/70 hover:bg-card text-[11px] text-slate-300 flex items-center justify-between gap-2 transition';
        btn.textContent = showChildren
          ? (en ? `Hide archived collab sub-sessions (${archivedChildCount})` : `隐藏已归档协作子会话 (${archivedChildCount})`)
          : (en ? `Show archived collab sub-sessions (${archivedChildCount})` : `显示已归档协作子会话 (${archivedChildCount})`);
        btn.addEventListener('click', () => setShowCollabChildren(!showChildren));
        els.settingsArchivedList.appendChild(btn);
      };

      if (!groups.length) {
        const emptyText = '暂无已归档会话';
        els.settingsArchivedList.innerHTML = `<div class="text-slate-500 text-xs text-center py-8">${emptyText}</div>`;
        appendArchivedCollabToggle();
        return;
      }

      const dirNameCounts = new Map();
      groups.forEach((g) => dirNameCounts.set(g.dirName, (dirNameCounts.get(g.dirName) || 0) + 1));

      els.settingsArchivedList.innerHTML = '';
      groups.forEach((grp) => {
        const duplicateName = (dirNameCounts.get(grp.dirName) || 0) > 1;
        const pathHint = duplicateName ? parentPathHint(grp.cwd) : '';
        const section = document.createElement('div');
        section.className = 'rounded-xl border border-border/70 bg-bg/60 overflow-hidden';

        const header = document.createElement('div');
        header.className = 'px-2.5 py-2 border-b border-border/50 flex items-center justify-between gap-2 bg-card/40';
        header.innerHTML = `
          <div class="flex items-center gap-1.5 min-w-0">
            <svg class="w-3.5 h-3.5 shrink-0 text-amber-400/80" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M2.25 12.75V12A2.25 2.25 0 014.5 9.75h15A2.25 2.25 0 0121.75 12v.75m-8.69-6.44l-2.12-2.12a1.5 1.5 0 00-1.061-.44H4.5A2.25 2.25 0 002.25 6v12a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18V9a2.25 2.25 0 00-2.25-2.25h-5.379a1.5 1.5 0 01-1.06-.44z"/></svg>
            <div class="min-w-0">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-medium text-slate-200 truncate" title="${escapeHtml(grp.cwd)}">${escapeHtml(grp.dirName)}</span>
                <span class="text-[10px] text-slate-500 shrink-0">${grp.sessions.length}</span>
              </div>
              ${pathHint ? `<div class="text-[10px] text-slate-500 truncate">${escapeHtml(pathHint)}</div>` : ''}
            </div>
          </div>
        `;

        const restoreAllBtn = document.createElement('button');
        restoreAllBtn.type = 'button';
        restoreAllBtn.className = 'px-2 py-0.5 rounded-lg text-[11px] text-emerald-300 hover:bg-emerald-950/70 active:scale-95 transition shrink-0';
        restoreAllBtn.title = `恢复 ${grp.dirName} 下全部已归档会话`;
        restoreAllBtn.textContent = '全部恢复';
        restoreAllBtn.addEventListener('click', () => {
          const ids = grp.sessions.map((s) => s.session_id);
          unarchiveSidebarSessions(ids, `目录「${grp.dirName}」`);
        });
        header.appendChild(restoreAllBtn);
        section.appendChild(header);

        const listWrap = document.createElement('div');
        listWrap.className = 'divide-y divide-border/40';
        grp.sessions.forEach((s) => {
          const row = document.createElement('div');
          row.className = 'flex items-center gap-1 pr-1.5 hover:bg-card/60 transition';

          const itemBtn = document.createElement('button');
          itemBtn.type = 'button';
          itemBtn.className = 'flex-1 min-w-0 text-left px-2.5 py-2 active:scale-[0.99]';
          const rel = formatRelativeTime(s.archived_at || s.updated_at);
          itemBtn.innerHTML = `
            <div class="flex items-center justify-between gap-2 min-w-0">
              <span class="text-xs text-slate-300 truncate">${escapeHtml(s.title || '新会话')}</span>
              ${rel ? `<span class="text-[10px] text-slate-500 shrink-0">${escapeHtml(rel)}</span>` : ''}
            </div>
          `;
          itemBtn.addEventListener('click', () => {
            closeSettingsModal();
            closeSidebar();
            showToast(`正在加载「${s.title || '会话'}」...`);
            if (typeof clearQueuedPrompts === 'function') clearQueuedPrompts();
            sendWs({
              type: 'switch_session',
              session_id: s.session_id,
              profile: s.profile || state.currentProfile || '',
              workdir: s.cwd,
              title: s.title,
            });
          });
          row.appendChild(itemBtn);

          const restoreBtn = document.createElement('button');
          restoreBtn.type = 'button';
          restoreBtn.className = 'p-1.5 rounded-lg text-slate-400 hover:text-emerald-300 hover:bg-emerald-950/60 active:scale-95 transition shrink-0';
          restoreBtn.title = '恢复此会话到列表';
          restoreBtn.innerHTML = '<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 15L3 9m0 0l6-6M3 9h12a6 6 0 010 12h-3"/></svg>';
          restoreBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            unarchiveSidebarSessions([s.session_id], s.title || '新会话');
          });
          row.appendChild(restoreBtn);

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'p-1.5 rounded-lg text-slate-500 hover:text-rose-300 hover:bg-rose-950/60 active:scale-95 transition shrink-0';
          delBtn.title = '永久移除此会话';
          delBtn.innerHTML = '<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>';
          delBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            removeSidebarSession(s.session_id, s.title || '新会话');
          });
          row.appendChild(delBtn);

          listWrap.appendChild(row);
        });
        section.appendChild(listWrap);
        els.settingsArchivedList.appendChild(section);
      });
      appendArchivedCollabToggle();
    }
