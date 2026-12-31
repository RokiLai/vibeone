    // =========================================================================
    // Unified Sidebar Virtual Collaboration Folder ("协作会话")
    // =========================================================================
    const _collabFolderDataByProfile = new Map();
    const _collabFolderChildMeta = new Map();
    let _collabFolderLastEntry = null;

    const _COLLAB_FOLDER_STATUS = {
      approval: { zh: '待确认', en: 'Pending', dot: 'bg-amber-400 animate-soft-pulse', pill: 'bg-amber-500/20 text-amber-300 border-amber-500/35', prio: 5, approval: true, active: true },
      running: { zh: '执行中', en: 'Running', dot: 'bg-blue-400 animate-soft-pulse', pill: 'bg-blue-500/20 text-blue-300 border-blue-500/35', prio: 4, approval: false, active: true },
      disconnected: { zh: '连接中断', en: 'Disconnected', dot: 'bg-amber-400 animate-soft-pulse', pill: 'bg-amber-500/20 text-amber-300 border-amber-500/35', prio: 4, approval: false, active: true },
      queued: { zh: '排队中', en: 'Queued', dot: 'bg-blue-400 animate-soft-pulse', pill: 'bg-blue-500/20 text-blue-300 border-blue-500/35', prio: 3, approval: false, active: true },
      cancelling: { zh: '正在停止', en: 'Cancelling', dot: 'bg-slate-400 animate-soft-pulse', pill: 'bg-slate-500/20 text-slate-300 border-slate-500/35', prio: 3, approval: false, active: true },
      submitted: { zh: '待验收', en: 'Submitted', dot: 'bg-purple-400', pill: 'bg-purple-500/20 text-purple-300 border-purple-500/35', prio: 2, approval: false, active: false },
      completed: { zh: '已验收', en: 'Completed', dot: 'bg-emerald-400', pill: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/35', prio: 1, approval: false, active: false },
      failed: { zh: '失败', en: 'Failed', dot: 'bg-rose-400', pill: 'bg-rose-500/20 text-rose-300 border-rose-500/35', prio: 1, approval: false, active: false },
      timed_out: { zh: '已超时', en: 'Timed Out', dot: 'bg-rose-400', pill: 'bg-rose-500/20 text-rose-300 border-rose-500/35', prio: 1, approval: false, active: false },
      cancelled: { zh: '已取消', en: 'Cancelled', dot: 'bg-slate-500', pill: 'bg-slate-500/20 text-slate-400 border-slate-500/35', prio: 1, approval: false, active: false },
      interrupted: { zh: '已中断', en: 'Interrupted', dot: 'bg-slate-500', pill: 'bg-slate-500/20 text-slate-400 border-slate-500/35', prio: 1, approval: false, active: false },
    };

    function _isCollabFolderEn() {
      return typeof window !== 'undefined' && typeof window.getVibeOneLang === 'function' && window.getVibeOneLang() === 'en';
    }

    function _collabFolderText(zh, en) {
      return _isCollabFolderEn() ? en : zh;
    }

    function _collabFolderEsc(v) {
      if (typeof escapeHtml === 'function') return escapeHtml(v);
      return String(v ?? '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
    }

    function _collabNormProfile(profile) {
      const raw = String(profile || '').trim();
      return raw.startsWith('local/') ? raw.slice(6) : raw;
    }

    function _collabProfileLabel(profile) {
      const norm = _collabNormProfile(profile);
      if (!norm) return '';
      return typeof profileDisplayName === 'function' ? String(profileDisplayName(norm) || norm) : norm;
    }

    function _collabWorkdirLabel(workdir) {
      const raw = String(workdir || '').trim().replaceAll('\\', '/');
      if (!raw) return '';
      if (typeof basenamePath === 'function') return String(basenamePath(raw) || raw);
      return raw.replace(/\/+$/, '').split('/').filter(Boolean).pop() || raw;
    }

    function _collabStatusInfo(status) {
      const key = String(status || '').trim().toLowerCase();
      if (_COLLAB_FOLDER_STATUS[key]) return _COLLAB_FOLDER_STATUS[key];
      const fallback = key || 'unknown';
      return {
        zh: fallback,
        en: fallback,
        dot: 'bg-slate-500',
        pill: 'bg-slate-500/20 text-slate-300 border-slate-500/35',
        prio: 0,
        approval: false,
        active: false,
      };
    }

    function _collabChildUniqueKey(child, fallbackIdx) {
      if (!child || typeof child !== 'object') return '';
      const sid = String(child.session_id || '').trim();
      const prof = _collabNormProfile(child.profile);
      if (!child.remote && sid) return `sid:${prof}:${sid}`;
      const tid = String(child.task_id || '').trim();
      const dev = String(child.device_id || '').trim();
      if (tid) return `task:${child.remote ? 'remote' : 'local'}:${dev}:${tid}`;
      if (sid) return `sid:${prof}:${sid}`;
      return `anon:${fallbackIdx}`;
    }

    function _buildChildSessionIndex(groups) {
      const ids = new Set();
      const scoped = new Set();
      for (const grp of Array.isArray(groups) ? groups : []) {
        for (const ch of Array.isArray(grp && grp.children) ? grp.children : []) {
          if (!ch || ch.remote) continue;
          const sid = String(ch.session_id || '').trim();
          if (!sid) continue;
          ids.add(sid);
          const prof = _collabNormProfile(ch.profile);
          if (prof) scoped.add(`${prof}:${sid}`);
        }
      }
      return { ids, scoped };
    }

    function recordSidebarCollaborationData(data) {
      if (!data || typeof data !== 'object') return;
      const prof = String(data.current_profile || (typeof state !== 'undefined' && state ? state.currentProfile : '') || '');
      const hasGroups = Array.isArray(data.collaboration_groups);
      const groups = hasGroups ? data.collaboration_groups : [];
      const entry = {
        hasGroups,
        groups,
        childIndex: _buildChildSessionIndex(groups),
      };
      _collabFolderDataByProfile.set(prof, entry);
      _collabFolderLastEntry = entry;
      if (typeof state !== 'undefined' && state) {
        state.collaborationGroups = hasGroups ? groups : null;
      }
    }

    function _getCollabFolderEntry() {
      const prof = String((typeof state !== 'undefined' && state ? state.currentProfile : '') || '');
      if (_collabFolderDataByProfile.has(prof)) return _collabFolderDataByProfile.get(prof);
      if (typeof state !== 'undefined' && state && Array.isArray(state.collaborationGroups)) {
        return {
          hasGroups: true,
          groups: state.collaborationGroups,
          childIndex: _buildChildSessionIndex(state.collaborationGroups),
        };
      }
      if (_collabFolderLastEntry) return _collabFolderLastEntry;
      return { hasGroups: false, groups: [], childIndex: { ids: new Set(), scoped: new Set() } };
    }

    function isSidebarCollabFolderMode() {
      return Boolean(_getCollabFolderEntry().hasGroups);
    }

    function isSidebarCollabChildSession(sessionId, profile) {
      const sid = String(sessionId || '').trim();
      if (!sid) return false;
      const entry = _getCollabFolderEntry();
      if (!entry.hasGroups) return false;
      const prof = _collabNormProfile(profile);
      if (prof && entry.childIndex.scoped.has(`${prof}:${sid}`)) return true;
      return entry.childIndex.ids.has(sid);
    }

    function _dedupeGroupChildren(children) {
      const ordered = [];
      const indexByKey = new Map();
      (Array.isArray(children) ? children : []).forEach((child, idx) => {
        if (!child || typeof child !== 'object') return;
        const key = _collabChildUniqueKey(child, idx);
        if (!key) return;
        if (!indexByKey.has(key)) {
          indexByKey.set(key, ordered.length);
          ordered.push({ key, child });
          return;
        }
        const pos = indexByKey.get(key);
        const prev = ordered[pos].child;
        const prevPrio = _collabStatusInfo(prev.status).prio;
        const nextPrio = _collabStatusInfo(child.status).prio;
        if (nextPrio > prevPrio || (nextPrio === prevPrio && (child.title || !prev.title))) {
          ordered[pos] = { key, child };
        }
      });
      return ordered;
    }

    function _parentMatchesQuery(group, q) {
      if (!q) return true;
      const fields = [
        group.parent_title,
        group.parent_id,
        group.parent_profile,
        _collabProfileLabel(group.parent_profile),
      ];
      return fields.some((f) => f && String(f).toLowerCase().includes(q));
    }

    function _childMatchesQuery(child, q, activeHits) {
      if (!q) return true;
      if (!child.remote && child.session_id && activeHits && typeof activeHits.has === 'function' && activeHits.has(child.session_id)) {
        return true;
      }
      const st = _collabStatusInfo(child.status);
      const fields = [
        child.title,
        child.task_id,
        child.session_id,
        child.profile,
        _collabProfileLabel(child.profile),
        child.device_name,
        child.device_id,
        child.workdir,
        _collabWorkdirLabel(child.workdir),
        child.status,
        st.zh,
        st.en,
        child.remote ? 'remote' : '',
        child.remote ? '远程' : '',
      ];
      return fields.some((f) => f && String(f).toLowerCase().includes(q));
    }

    function getSidebarCollabFolderView(rawQ, activeHits) {
      const entry = _getCollabFolderEntry();
      if (!entry.hasGroups) return null;
      const cleanQ = String(rawQ || '').trim();
      const q = cleanQ.toLowerCase();
      const groups = [];
      const uniqueKeys = new Set();
      const activeKeys = new Set();
      const approvalKeys = new Set();
      const curSid = typeof state !== 'undefined' && state ? String(state.currentSessionId || '') : '';
      const curProf = typeof state !== 'undefined' && state ? _collabNormProfile(state.currentProfile) : '';
      let hasCurrent = false;

      for (const rawGroup of Array.isArray(entry.groups) ? entry.groups : []) {
        if (!rawGroup || typeof rawGroup !== 'object') continue;
        const deduped = _dedupeGroupChildren(rawGroup.children);
        if (!deduped.length) continue;
        const parentHit = q ? _parentMatchesQuery(rawGroup, q) : true;
        const matched = q
          ? (parentHit ? deduped : deduped.filter((item) => _childMatchesQuery(item.child, q, activeHits)))
          : deduped;
        if (!matched.length) continue;

        const items = matched.map(({ key, child }) => {
          uniqueKeys.add(key);
          const st = _collabStatusInfo(child.status);
          if (st.approval) approvalKeys.add(key);
          else if (st.active) activeKeys.add(key);
          const childProf = _collabNormProfile(child.profile);
          const isCurrent =
            !child.remote &&
            Boolean(child.session_id) &&
            Boolean(curSid) &&
            String(child.session_id) === curSid &&
            (!childProf || !curProf || childProf === curProf);
          if (isCurrent) hasCurrent = true;
          const hit = !child.remote && child.session_id && activeHits && typeof activeHits.get === 'function'
            ? activeHits.get(child.session_id) : null;
          return { key, child, isCurrent, hit };
        });

        groups.push({ group: rawGroup, items });
      }

      return {
        rawQ: cleanQ,
        groups,
        totalUniqueChildren: uniqueKeys.size,
        approvalCount: approvalKeys.size,
        activeCount: activeKeys.size,
        hasCurrent,
      };
    }

    function _renderCollabFolderIcon(colorClass) {
      return `<svg class="w-3.5 h-3.5 shrink-0 ${colorClass}" fill="none" stroke="currentColor" stroke-width="1.9" viewBox="0 0 20 20"><circle cx="5" cy="4" r="2.2"/><circle cx="15" cy="10" r="2.2"/><circle cx="5" cy="16" r="2.2"/><path stroke-linecap="round" stroke-linejoin="round" d="M5 6.3v7.4M5 7q0 3 4 3h3.8"/></svg>`;
    }

    function renderSidebarCollabFolder(view, mountTarget) {
      _collabFolderChildMeta.clear();
      if (!view || !view.totalUniqueChildren || !mountTarget || typeof document === 'undefined' || typeof document.createElement !== 'function') {
        return;
      }
      const isSearching = Boolean(view.rawQ);
      const expanded = isSearching || Boolean(typeof state !== 'undefined' && state && state.collabFolderExpanded);
      const isCollapsed = !expanded;
      const folderTitle = _collabFolderText('协作会话', 'Collaboration Sessions');
      const folderHint = _collabFolderText(
        `协作会话（共 ${view.totalUniqueChildren} 个子会话）`,
        `Collaboration Sessions (${view.totalUniqueChildren} sub-sessions)`
      );

      const section = document.createElement('div');
      section.id = 'sidebar-collab-folder';
      section.className = 'space-y-0.5';
      if (section.setAttribute) {
        section.setAttribute('data-collab-folder', '1');
        section.setAttribute('data-collab-collapsed', isCollapsed ? '1' : '0');
        section.setAttribute('data-i18n-skip', '1');
      }

      const headerRow = document.createElement('div');
      headerRow.className = `group flex items-center justify-between gap-1 px-2 py-1.5 rounded-lg transition ${
        isCollapsed && view.approvalCount > 0 ? 'bg-amber-500/10 hover:bg-amber-500/15 border border-amber-500/25'
          : isCollapsed && view.activeCount > 0 ? 'bg-blue-500/10 hover:bg-blue-500/15 border border-blue-500/25'
          : 'hover:bg-card/70'
      }`;

      const iconColor =
        view.approvalCount > 0 ? 'text-amber-400'
          : view.activeCount > 0 ? 'text-blue-400'
          : view.hasCurrent ? 'text-indigo-400'
          : 'text-indigo-400/85';

      const statusBadges = [
        view.approvalCount > 0
          ? `<span class="inline-flex items-center gap-1 text-[10px] px-1.5 py-[1px] rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/35 shrink-0" title="${_collabFolderEsc(_collabFolderText(`${view.approvalCount} 个协作任务待确认`, `${view.approvalCount} collab task(s) pending approval`))}"><span class="w-1.5 h-1.5 rounded-full bg-amber-400 animate-soft-pulse"></span><span>${view.approvalCount}</span></span>`
          : '',
        view.activeCount > 0
          ? `<span class="inline-flex items-center gap-1 text-[10px] px-1.5 py-[1px] rounded-full bg-blue-500/20 text-blue-300 border border-blue-500/35 shrink-0" title="${_collabFolderEsc(_collabFolderText(`${view.activeCount} 个协作任务运行中`, `${view.activeCount} collab task(s) active`))}"><span class="w-1.5 h-1.5 rounded-full bg-blue-400 animate-soft-pulse"></span><span>${view.activeCount}</span></span>`
          : '',
      ].join('');

      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'flex-1 min-w-0 flex items-center gap-1.5 text-left';
      toggleBtn.title = folderHint;
      if (toggleBtn.setAttribute) {
        toggleBtn.setAttribute('data-sb-action', 'toggle-collab-folder');
        toggleBtn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
        toggleBtn.setAttribute('data-i18n-skip', '1');
      }
      toggleBtn.innerHTML = `
        <svg class="w-3 h-3 text-slate-500 shrink-0 transition-transform ${isCollapsed ? '-rotate-90' : ''}" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M19.5 8.25l-7.5 7.5-7.5-7.5"/></svg>
        ${_renderCollabFolderIcon(iconColor)}
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-1.5 min-w-0">
            <span class="text-xs font-semibold ${view.hasCurrent || view.approvalCount > 0 || view.activeCount > 0 ? 'text-slate-100' : 'text-slate-300'} truncate">${_collabFolderEsc(folderTitle)}</span>
            <span class="text-[10px] text-slate-500 shrink-0" data-collab-folder-count="${view.totalUniqueChildren}">${view.totalUniqueChildren}</span>
            ${statusBadges}
          </div>
        </div>
      `;
      headerRow.appendChild(toggleBtn);
      section.appendChild(headerRow);

      if (expanded) {
        const bodyWrap = document.createElement('div');
        bodyWrap.className = 'pl-3 space-y-1.5';
        if (bodyWrap.setAttribute) bodyWrap.setAttribute('data-collab-folder-body', '1');

        view.groups.forEach((entry, gIdx) => {
          const grp = entry.group;
          const parentTitle = String(grp.parent_title || grp.parent_id || _collabFolderText('主控会话', 'Parent session'));
          const parentProfLabel = _collabProfileLabel(grp.parent_profile);

          const parentSec = document.createElement('div');
          parentSec.className = 'space-y-0.5';
          if (parentSec.setAttribute) {
            parentSec.setAttribute('data-collab-parent-group', String(grp.parent_id || ''));
            if (grp.parent_profile) parentSec.setAttribute('data-collab-parent-profile', String(grp.parent_profile));
          }

          const parentHdr = document.createElement('div');
          parentHdr.className = 'flex items-center justify-between gap-1.5 px-2 pt-1 pb-0.5 text-[11px] text-slate-400';
          parentHdr.title = parentProfLabel ? `${parentTitle} · ${parentProfLabel}` : parentTitle;
          parentHdr.innerHTML = `
            <div class="flex items-center gap-1.5 min-w-0 flex-1">
              ${parentProfLabel ? `<span class="text-[9px] px-1 py-[0.5px] rounded bg-slate-800/90 text-slate-300 border border-border/60 shrink-0">${_collabFolderEsc(parentProfLabel)}</span>` : ''}
              <span class="truncate font-medium text-slate-300/90">${_collabFolderEsc(parentTitle)}</span>
            </div>
            <span class="text-[10px] text-slate-500 shrink-0" data-collab-parent-count="${entry.items.length}">${entry.items.length}</span>
          `;
          parentSec.appendChild(parentHdr);

          const listWrap = document.createElement('div');
          listWrap.className = 'space-y-0.5';

          entry.items.forEach(({ key, child, isCurrent, hit }) => {
            const clickKey = `${gIdx}:${key}`;
            _collabFolderChildMeta.set(clickKey, { group: grp, child });
            const st = _collabStatusInfo(child.status);
            const statusText = _isCollabFolderEn() ? st.en : st.zh;
            const childTitle = String(child.title || child.task_id || _collabFolderText('协作子会话', 'Collab sub-session'));
            const profLabel = _collabProfileLabel(child.profile);
            const devLabel = child.remote ? String(child.device_name || child.device_id || _collabFolderText('远程设备', 'Remote device')) : '';
            const dirLabel = _collabWorkdirLabel(child.workdir);
            const metaParts = [];
            if (devLabel) metaParts.push(devLabel);
            if (profLabel) metaParts.push(profLabel);
            if (dirLabel) metaParts.push(dirLabel);

            const rowWrap = document.createElement('div');
            rowWrap.className = `group/sess rounded-xl transition flex items-center gap-1 pr-1 ${
              isCurrent
                ? 'bg-blue-600/20 border border-blue-500/45 text-white'
                : 'border border-transparent hover:bg-card text-slate-300'
            }`;
            if (rowWrap.setAttribute) {
              rowWrap.setAttribute('data-collab-child-row', '1');
              rowWrap.setAttribute('data-collab-remote', child.remote ? '1' : '0');
              if (child.status) rowWrap.setAttribute('data-collab-status', String(child.status));
            }

            const itemBtn = document.createElement('button');
            itemBtn.type = 'button';
            itemBtn.className = 'flex-1 min-w-0 text-left px-2.5 py-2 active:scale-[0.99]';
            itemBtn.title = [childTitle, ...metaParts].filter(Boolean).join(' · ');
            if (itemBtn.setAttribute) {
              itemBtn.setAttribute('data-sb-action', 'open-collab-child');
              itemBtn.setAttribute('data-collab-child-key', clickKey);
              if (child.task_id) itemBtn.setAttribute('data-task-id', String(child.task_id));
              if (child.session_id) itemBtn.setAttribute('data-sid', String(child.session_id));
              itemBtn.setAttribute('data-i18n-skip', '1');
            }

            const remotePill = child.remote
              ? `<span class="text-[9px] px-1 py-[0.5px] rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 shrink-0">${_collabFolderEsc(_collabFolderText('远程', 'Remote'))}</span>`
              : '';
            const statusPill = child.status
              ? `<span class="text-[10px] px-1.5 py-0.5 rounded-full border shrink-0 ${st.pill}">${_collabFolderEsc(statusText)}</span>`
              : '';
            const metaLine = metaParts.length
              ? `<div class="mt-0.5 pl-3 text-[10px] text-slate-500 truncate">${_collabFolderEsc(metaParts.join(' · '))}</div>`
              : '';
            const snippetHtml =
              hit && hit.snippet && typeof highlightSearchSnippet === 'function' && typeof formatMatchTypeLabel === 'function'
                ? `<div class="mt-1 pl-3 text-[11px] leading-snug text-slate-400 line-clamp-2 break-words"><span class="inline-block text-[10px] px-1 rounded bg-slate-800/90 text-slate-300 border border-border/60 mr-1">${_collabFolderEsc(formatMatchTypeLabel(hit.match_type))}</span>${highlightSearchSnippet(hit.snippet, view.rawQ)}</div>`
                : '';

            itemBtn.innerHTML = `
              <div class="flex items-center justify-between gap-2 min-w-0">
                <div class="flex items-center gap-1.5 min-w-0 flex-1">
                  <span class="w-1.5 h-1.5 rounded-full shrink-0 ${st.dot}"></span>
                  ${remotePill}
                  <span class="text-xs ${isCurrent ? 'font-medium text-white' : 'text-slate-300'} truncate">${_collabFolderEsc(childTitle)}</span>
                </div>
                ${statusPill}
              </div>
              ${metaLine}
              ${snippetHtml}
            `;

            rowWrap.appendChild(itemBtn);
            listWrap.appendChild(rowWrap);
          });

          parentSec.appendChild(listWrap);
          bodyWrap.appendChild(parentSec);
        });

        section.appendChild(bodyWrap);
      }

      mountTarget.appendChild(section);
    }

    function handleSidebarCollabClick(action, btn) {
      if (action === 'toggle-collab-folder') {
        const rawQ = (typeof els !== 'undefined' && els && els.sidebarSearch ? (els.sidebarSearch.value || '') : '').trim();
        if (!rawQ && typeof state !== 'undefined' && state) {
          state.collabFolderExpanded = !state.collabFolderExpanded;
          if (typeof renderSidebarSessions === 'function') renderSidebarSessions({ force: true });
        }
        return true;
      }
      if (action === 'open-collab-child') {
        const key = btn && btn.getAttribute ? (btn.getAttribute('data-collab-child-key') || '') : '';
        const meta = _collabFolderChildMeta.get(key);
        if (!meta) return true;
        const opener = typeof openCollaborationChild === 'function'
          ? openCollaborationChild
          : (typeof window !== 'undefined' && typeof window.openCollaborationChild === 'function' ? window.openCollaborationChild : null);
        if (opener) opener(meta.group, meta.child);
        return true;
      }
      return false;
    }
