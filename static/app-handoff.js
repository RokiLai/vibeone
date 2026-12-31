    // =========================================================================
    // Explicit Cross-Profile / Cross-Engine Session Handoff
    // =========================================================================
    const _handoffState = {
      selectedProfile: '',
      previewDirty: false,
      previewText: '',
      loadingPreview: false,
      submitting: false,
    };

    function _handoffBaseDir(path) {
      if (typeof basenamePath === 'function') return basenamePath(path);
      const raw = String(path || '').replace(/\/+$/, '');
      if (!raw) return '';
      const idx = raw.lastIndexOf('/');
      return idx >= 0 ? raw.slice(idx + 1) || '/' : raw;
    }

    function _setHandoffError(msg) {
      const errEl = document.getElementById('handoff-error');
      if (!errEl) return;
      const clean = String(msg || '').trim();
      errEl.textContent = clean;
      errEl.classList.toggle('hidden', !clean);
    }

    function renderHandoffProfileOptions() {
      const box = document.getElementById('handoff-profile-list');
      const submitBtn = document.getElementById('btn-handoff-submit');
      if (!box) return;
      const logged = (state.profiles || []).filter((p) => p && p.logged_in);
      if (!logged.length) {
        box.innerHTML = '<div class="text-xs text-slate-400 px-3 py-2 rounded-xl border border-border/60 bg-bg/80">暂无已登录的目标账号，请先在「设置 → 账号池」中登录。</div>';
        if (submitBtn) submitBtn.disabled = true;
        return;
      }
      if (!logged.some((p) => p.name === _handoffState.selectedProfile)) {
        const alt = logged.find((p) => p.name !== state.currentProfile);
        _handoffState.selectedProfile = (alt || logged[0]).name;
      }
      if (submitBtn) submitBtn.disabled = _handoffState.submitting || !_handoffState.selectedProfile;

      box.innerHTML = logged
        .map((p) => {
          const isSelected = p.name === _handoffState.selectedProfile;
          const isCur = p.name === state.currentProfile;
          const badge = p.backend === 'codex'
            ? '<span class="px-1.5 py-[1px] rounded bg-emerald-500/20 text-emerald-300 text-[10px] border border-emerald-500/30 shrink-0">Codex</span>'
            : '<span class="px-1.5 py-[1px] rounded bg-blue-500/20 text-blue-300 text-[10px] border border-blue-500/30 shrink-0">Agy</span>';
          const statusLabel = isCur
            ? '<span class="text-[10px] text-amber-300 shrink-0">(当前账号 · 精简续接)</span>'
            : p.warm
              ? '<span class="text-[10px] text-emerald-300 shrink-0">已预热</span>'
              : '<span class="text-[10px] text-slate-400 shrink-0">按需启动</span>';
          const emailHint = p.email ? `<span class="text-[11px] text-slate-400 truncate">${escapeHtml(p.email)}</span>` : '';
          return `
            <button
              type="button"
              data-handoff-profile="${escapeHtml(p.name)}"
              class="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-xl text-left text-xs transition active:scale-[0.99] ${
                isSelected
                  ? 'bg-blue-600/25 border border-blue-500/45 text-blue-100'
                  : 'bg-bg/80 hover:bg-card border border-border/60 text-slate-200'
              }"
            >
              <span class="flex items-center gap-2 min-w-0 flex-1">
                ${badge}
                <span class="font-medium shrink-0">${escapeHtml(profileDisplayName(p.name))}</span>
                ${emailHint}
              </span>
              ${statusLabel}
            </button>
          `;
        })
        .join('');
    }

    async function loadHandoffPreview({ force = false } = {}) {
      if (_handoffState.loadingPreview || !state.currentSessionId) return;
      const previewEl = document.getElementById('handoff-preview-text');
      const metaEl = document.getElementById('handoff-preview-meta');
      const noteEl = document.getElementById('handoff-note-input');
      _handoffState.loadingPreview = true;
      if (metaEl) metaEl.textContent = '生成中...';
      try {
        const res = await apiFetch('/api/session/handoff/preview', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({
            source_profile: state.currentProfile || undefined,
            source_session_id: state.currentSessionId,
            note: noteEl ? noteEl.value.trim() : '',
          }),
        });
        if (res.status === 401) {
          closeHandoffModal();
          showAuthOverlay();
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        _handoffState.previewText = String(data.summary_markdown || '');
        if (previewEl && (force || !_handoffState.previewDirty)) {
          previewEl.value = _handoffState.previewText;
          _handoffState.previewDirty = false;
        }
        if (metaEl) {
          metaEl.textContent = `约 ${Number(data.turn_count || 0)} 轮 · ${Number(data.chars || 0)} 字`;
        }
      } catch (err) {
        if (metaEl) metaEl.textContent = '预览失败';
        _setHandoffError(err.message || '生成交接预览失败');
      } finally {
        _handoffState.loadingPreview = false;
      }
    }

    function closeHandoffModal() {
      const modal = document.getElementById('handoff-modal');
      if (modal) modal.classList.add('hidden');
    }

    async function openHandoffModal(preselectProfile = '') {
      if (!state.currentSessionId || !Array.isArray(state.items) || !state.items.length) {
        showToast('当前会话暂无可交接的对话内容', true);
        return;
      }
      const modal = document.getElementById('handoff-modal');
      if (!modal) return;

      const metaEl = document.getElementById('handoff-source-meta');
      if (metaEl) {
        const dirLabel = _handoffBaseDir(state.currentWorkdir) || '-';
        metaEl.textContent = `来自 ${profileDisplayName(state.currentProfile)} · ${dirLabel}`;
      }
      const noteEl = document.getElementById('handoff-note-input');
      const previewEl = document.getElementById('handoff-preview-text');
      const detailsEl = document.getElementById('handoff-preview-details');
      const archiveEl = document.getElementById('handoff-archive-source');
      if (noteEl) noteEl.value = '';
      if (previewEl) previewEl.value = '';
      if (detailsEl) detailsEl.open = false;
      if (archiveEl) archiveEl.checked = false;
      _handoffState.previewDirty = false;
      _handoffState.previewText = '';
      _setHandoffError('');

      modal.classList.remove('hidden');

      if (!Array.isArray(state.profiles) || !state.profiles.length) {
        if (typeof loadProfiles === 'function') await loadProfiles();
      }
      const wanted = String(preselectProfile || '').trim();
      const logged = (state.profiles || []).filter((p) => p && p.logged_in);
      if (wanted) {
        const matched = logged.find((p) => p.name === wanted);
        if (matched) {
          _handoffState.selectedProfile = matched.name;
        } else {
          _handoffState.selectedProfile = '';
          _setHandoffError(`未找到已登录账号「${profileDisplayName(wanted)}」，请在下方选择目标账号`);
        }
      } else {
        const alt = logged.find((p) => p.name !== state.currentProfile);
        _handoffState.selectedProfile = (alt || logged[0] || {}).name || '';
      }
      renderHandoffProfileOptions();
      await loadHandoffPreview({ force: true });
    }

    function navigateToProfileSession(profile, sessionId, opts = {}) {
      const targetProf = String(profile || '').trim();
      const targetSid = String(sessionId || '').trim();
      if (!targetProf || !targetSid) return;
      if (targetProf === state.currentProfile && targetSid === state.currentSessionId) return;

      const targetWorkdir = String(opts.workdir || '').trim();
      const targetTitle = String(opts.title || '').trim();

      if (targetProf === state.currentProfile) {
        if (!sendWs({
          type: 'switch_session',
          session_id: targetSid,
          workdir: targetWorkdir || undefined,
          title: targetTitle || undefined,
        })) {
          return;
        }
        if (typeof enterSessionView === 'function') enterSessionView();
        state.switchingToProfile = '';
        state.switchingToSessionId = targetSid;
        if (typeof _snapshotCurrentProfileCache === 'function') _snapshotCurrentProfileCache();
        const restored =
          typeof restoreCachedSessionView === 'function' &&
          restoreCachedSessionView(targetProf, targetSid);
        if (!restored) {
          state.currentSessionId = targetSid;
          if (targetWorkdir) state.currentWorkdir = targetWorkdir;
          if (typeof showSessionSwitchPlaceholder === 'function') {
            showSessionSwitchPlaceholder(targetTitle || '会话', targetWorkdir || state.currentWorkdir);
          }
        }
        state.isBusy = false;
        if (els.busyBadge) els.busyBadge.classList.toggle('hidden', true);
        if (typeof updateComposerActionButton === 'function') updateComposerActionButton();
        if (state.pendingPermissions && typeof state.pendingPermissions.clear === 'function') {
          state.pendingPermissions.clear();
        }
        if (typeof renderPermissions === 'function') renderPermissions();
        if (typeof clearQueuedPrompts === 'function') clearQueuedPrompts();
        if (state.lastSessionByProfile) state.lastSessionByProfile.set(targetProf, targetSid);
        if (typeof persistCurrentView === 'function') persistCurrentView();
        if (typeof renderSidebarSessions === 'function') renderSidebarSessions({ force: true });
        if (typeof loadSidebarSessions === 'function') loadSidebarSessions(true, { forceRefresh: true });
        return;
      }

      if (typeof _snapshotCurrentProfileCache === 'function') _snapshotCurrentProfileCache();
      if (state.lastSessionByProfile) state.lastSessionByProfile.set(targetProf, targetSid);
      const targetInfo = (state.profiles || []).find((p) => p && p.name === targetProf);
      const targetEmail = String(opts.email || (targetInfo && targetInfo.email) || '');
      if (typeof _applyOptimisticProfileView === 'function') {
        _applyOptimisticProfileView(targetProf, targetEmail);
      }
      if (state.currentSessionId !== targetSid) {
        state.currentSessionId = targetSid;
        if (targetWorkdir) state.currentWorkdir = targetWorkdir;
        if (typeof showSessionSwitchPlaceholder === 'function') {
          showSessionSwitchPlaceholder(targetTitle || targetProf, targetWorkdir || state.currentWorkdir);
        }
        if (typeof persistCurrentView === 'function') persistCurrentView();
      }
      const wsPayload = typeof buildSwitchProfileWsPayload === 'function'
        ? buildSwitchProfileWsPayload(targetProf, targetSid)
        : { type: 'switch_profile', profile: targetProf, view: 'session', session_id: targetSid };
      if (sendWs(wsPayload)) {
        if (typeof enterSessionView === 'function') enterSessionView();
        state.switchingToProfile = targetProf;
        state.switchingToSessionId = targetSid;
      } else {
        state.switchingToProfile = '';
        state.switchingToSessionId = '';
        state.switchingToView = '';
        state.pendingSessionOpen = false;
      }
      if (typeof loadSidebarSessions === 'function') loadSidebarSessions(true, { forceRefresh: true });
      if (typeof loadProfiles === 'function') loadProfiles();
    }

    async function submitHandoff() {
      if (_handoffState.submitting) return;
      const targetProfile = String(_handoffState.selectedProfile || '').trim();
      if (!targetProfile) {
        _setHandoffError('请选择目标账号');
        return;
      }
      const submitBtn = document.getElementById('btn-handoff-submit');
      const noteEl = document.getElementById('handoff-note-input');
      const previewEl = document.getElementById('handoff-preview-text');
      const archiveEl = document.getElementById('handoff-archive-source');
      _handoffState.submitting = true;
      _setHandoffError('');
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = '正在交接...';
      }
      try {
        const res = await apiFetch('/api/session/handoff', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({
            source_profile: state.currentProfile || undefined,
            source_session_id: state.currentSessionId,
            target_profile: targetProfile,
            note: noteEl ? noteEl.value.trim() : '',
            context_override: _handoffState.previewDirty && previewEl ? previewEl.value : null,
            archive_source: Boolean(archiveEl && archiveEl.checked),
          }),
        });
        if (res.status === 401) {
          closeHandoffModal();
          showAuthOverlay();
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        closeHandoffModal();
        navigateToProfileSession(data.target_profile, data.target_session_id, {
          email: data.target_email || '',
          workdir: data.workdir || '',
          title: data.title || '',
        });
        showToast(`已交接至 ${profileDisplayName(data.target_profile)}，发送首条消息时将自动注入上下文`);
      } catch (err) {
        const msg = err.message || '交接失败';
        _setHandoffError(msg);
        showToast(`交接失败: ${msg}`, true);
      } finally {
        _handoffState.submitting = false;
        if (submitBtn) {
          submitBtn.disabled = !targetProfile;
          submitBtn.textContent = '确认交接并切换';
        }
      }
    }

    function renderHandoffCardDom(node, item, container) {
      const targetContainer = container || els.chatList;
      let el = node;
      let wasOpen = false;
      if (!el) {
        el = document.createElement('div');
        el.dataset.itemId = item.id;
        el.dataset.itemType = 'handoff';
        el.className = 'rounded-2xl border border-blue-500/35 bg-surface px-3.5 py-3 shadow-sm space-y-2';
        targetContainer.appendChild(el);
      } else {
        const det = el.querySelector('details');
        wasOpen = Boolean(det && det.open);
      }
      const isInjected = item.status === 'injected';
      const statusBadge = isInjected
        ? '<span class="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 shrink-0">已注入</span>'
        : '<span class="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/35 shrink-0">待注入</span>';
      const srcProfile = String(item.source_profile || '').trim() || 'default';
      const srcTitle = String(item.source_title || '').trim() || '原会话';
      const srcSid = String(item.source_session_id || '').trim();
      const srcWorkdir = String(item.workdir || '').trim();
      const turnCount = Number(item.turn_count || 0);
      const chars = Number(item.chars || 0);
      const clockStr = typeof formatClockTime === 'function' ? formatClockTime(item.ts) : '';
      const noteText = String(item.note || '').trim();
      const ctxText = String(item.text || '');

      const jumpBtnHtml = srcSid
        ? `<button
             type="button"
             class="btn-handoff-jump-source px-2 py-1 rounded-lg border border-border bg-bg hover:bg-card text-[11px] text-blue-300 active:scale-95 transition shrink-0"
             data-source-profile="${escapeHtml(srcProfile)}"
             data-source-session-id="${escapeHtml(srcSid)}"
             data-source-workdir="${escapeHtml(srcWorkdir)}"
             data-source-title="${escapeHtml(srcTitle)}"
           >回看原会话</button>`
        : '';

      const noteHtml = noteText
        ? `<div class="rounded-xl border border-amber-500/35 bg-amber-950/35 px-2.5 py-1.5 text-[11px] text-amber-200 whitespace-pre-wrap break-words">${escapeHtml(noteText)}</div>`
        : '';

      const statusHint = isInjected
        ? '交接上下文已随首条消息注入当前引擎。'
        : '发送首条消息时将自动注入以下交接上下文，不会额外消耗对话额度。';

      el.innerHTML = `
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-1.5 min-w-0">
              <span class="w-2 h-2 rounded-full ${isInjected ? 'bg-emerald-400' : 'bg-amber-400 animate-soft-pulse'} shrink-0"></span>
              <span class="text-xs font-semibold text-blue-200 truncate">从 ${escapeHtml(srcProfile === 'default' ? 'agy' : srcProfile)} 交接 · ${escapeHtml(srcTitle)}</span>
              ${statusBadge}
            </div>
            <div class="text-[10px] text-slate-400 mt-0.5 flex items-center gap-2">
              <span>${turnCount} 轮 · ${chars} 字</span>
              ${clockStr ? `<span>${escapeHtml(clockStr)}</span>` : ''}
            </div>
          </div>
          ${jumpBtnHtml}
        </div>
        <div class="text-[11px] text-slate-400 leading-relaxed">${escapeHtml(statusHint)}</div>
        ${noteHtml}
        <details class="rounded-xl border border-border/70 bg-bg/80 overflow-hidden"${wasOpen ? ' open' : ''}>
          <summary class="px-2.5 py-1.5 text-[11px] text-slate-300 cursor-pointer select-none hover:bg-card/70">查看交接上下文</summary>
          <pre class="px-2.5 py-2 border-t border-border/60 whitespace-pre-wrap break-words font-mono text-[11px] text-slate-300 max-h-64 overflow-y-auto selectable-text">${escapeHtml(ctxText)}</pre>
        </details>
      `;
      return el;
    }

    (function bindHandoffEvents() {
      if (typeof document === 'undefined') return;
      const headerBtn = document.getElementById('btn-header-handoff');
      if (headerBtn) headerBtn.addEventListener('click', () => openHandoffModal());

      const closeBtn = document.getElementById('btn-handoff-close');
      if (closeBtn) closeBtn.addEventListener('click', closeHandoffModal);

      const modal = document.getElementById('handoff-modal');
      if (modal) {
        modal.addEventListener('click', (e) => {
          if (e.target === modal) closeHandoffModal();
        });
      }

      const profileList = document.getElementById('handoff-profile-list');
      if (profileList) {
        profileList.addEventListener('click', (e) => {
          const btn = e.target && e.target.closest ? e.target.closest('[data-handoff-profile]') : null;
          if (!btn) return;
          _handoffState.selectedProfile = btn.getAttribute('data-handoff-profile') || '';
          _setHandoffError('');
          renderHandoffProfileOptions();
        });
      }

      const refreshBtn = document.getElementById('btn-handoff-preview-refresh');
      if (refreshBtn) {
        refreshBtn.addEventListener('click', () => {
          _handoffState.previewDirty = false;
          loadHandoffPreview({ force: true });
        });
      }

      const previewInput = document.getElementById('handoff-preview-text');
      if (previewInput) {
        previewInput.addEventListener('input', () => {
          _handoffState.previewDirty = true;
        });
      }

      const submitBtn = document.getElementById('btn-handoff-submit');
      if (submitBtn) submitBtn.addEventListener('click', submitHandoff);

      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && modal && !modal.classList.contains('hidden')) {
          closeHandoffModal();
        }
      });

      if (typeof els !== 'undefined' && els.chatList && els.chatList.addEventListener) {
        els.chatList.addEventListener('click', (e) => {
          const btn = e.target && e.target.closest ? e.target.closest('.btn-handoff-jump-source') : null;
          if (!btn || !els.chatList.contains(btn)) return;
          navigateToProfileSession(
            btn.dataset.sourceProfile || '',
            btn.dataset.sourceSessionId || '',
            {
              workdir: btn.dataset.sourceWorkdir || '',
              title: btn.dataset.sourceTitle || '',
            }
          );
        });
      }
    })();
