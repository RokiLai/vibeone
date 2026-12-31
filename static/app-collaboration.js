    // =========================================================================
    // Agent Collaboration Controller (Settings, Tasks, Polling & Chat Observer)
    // =========================================================================
    const _collab = {
      data: null,
      draftMode: 'off',
      draftStrategy: 'balanced',
      draftAgents: new Set(),
      modalOpen: false,
      saving: false,
      loading: false,
      activeTab: '',
      openReworkTid: '',
      groupOpenState: new Map(),
      lastKey: '',
      pollTimer: null,
      collapseRaf: null,
    };

    function _collabSessionKey() {
      return `${state.currentProfile || ''}|${state.currentSessionId || ''}`;
    }

    function _collabSupported() {
      return Boolean(state.currentSessionId && state.currentProfile && state.currentProfile !== 'muse');
    }

    function _setCollabError(msg) {
      const el = document.getElementById('collab-error');
      if (!el) return;
      const clean = String(msg || '').trim();
      el.textContent = clean;
      el.classList.toggle('hidden', !clean);
    }

    function _syncDraftFromData(data) {
      _collab.draftMode = data?.mode || 'off';
      _collab.draftStrategy = Object.prototype.hasOwnProperty.call(COLLAB_STRATEGY_HINTS, data?.strategy)
        ? data.strategy : 'balanced';
      _collab.draftAgents = new Set(Array.isArray(data?.agents) ? data.agents : []);
      if (_collab.draftMode === 'off' && !_collab.draftAgents.size && Array.isArray(data?.choices)) {
        data.choices.forEach((c) => { if (c && c.name && !c.device_id) _collab.draftAgents.add(c.name); });
      }
      if (typeof collabMembers !== 'undefined') collabMembers.sync(data, Boolean(_collab.compact));
    }

    function renderCollabModal() {
      const modal = document.getElementById('collab-modal');
      if (!modal || modal.classList.contains('hidden')) return;
      const data = _collab.data;
      const metaEl = document.getElementById('collab-modal-meta');
      if (metaEl) {
        const profName = typeof profileDisplayName === 'function' ? profileDisplayName(state.currentProfile) : state.currentProfile;
        metaEl.textContent = `${profName} · ${(state.currentSessionId || '').slice(0, 12)}`;
      }
      const noticeEl = document.getElementById('collab-notice');
      let notice = '';
      if (data?.fixed) notice = COLLAB_ERROR_MAP.fixed;
      else if (data?.other) notice = COLLAB_ERROR_MAP.other;
      if (noticeEl) {
        noticeEl.textContent = notice;
        noticeEl.classList.toggle('hidden', !notice);
      }

      const parentCard = document.getElementById('collab-parent-card');
      const parentMeta = document.getElementById('collab-parent-meta');
      if (parentCard) {
        const isChild = Boolean(data?.child);
        parentCard.classList.toggle('hidden', !isChild);
        if (isChild && parentMeta) {
          const p = data.parent;
          const pName = p && typeof profileDisplayName === 'function' ? profileDisplayName(p.profile) : (p?.profile || '');
          parentMeta.textContent = p ? `${pName} · ${p.title || p.session_id}` : '';
        }
      }

      const isChild = Boolean(data?.child);
      const locked = Boolean(!data || data.fixed || isChild || data.other);
      const tasks = Array.isArray(data?.tasks) ? data.tasks : [];
      if (isChild || collabLinks.detail()) _collab.activeTab = 'tasks';
      else if (!_collab.activeTab) _collab.activeTab = tasks.length > 0 ? 'tasks' : 'settings';
      renderCollabModalTabs(_collab.activeTab, tasks.length, isChild);

      document.querySelectorAll('.collab-mode-btn').forEach((btn) => {
        const m = btn.getAttribute('data-collab-mode');
        const selected = m === _collab.draftMode;
        btn.disabled = locked || _collab.saving;
        btn.classList.toggle('border-blue-500/60', selected);
        btn.classList.toggle('bg-blue-600/20', selected);
        btn.classList.toggle('opacity-50', locked);
      });

      renderCollabStrategy(_collab.draftMode, _collab.draftStrategy, locked || _collab.saving);
      const agentsWrap = document.getElementById('collab-agents-wrap');
      if (agentsWrap) agentsWrap.classList.toggle('hidden', _collab.draftMode === 'off');

      const agentList = document.getElementById('collab-agent-list');
      if (agentList) {
        const choices = Array.isArray(data?.choices) ? data.choices : [];
        if (typeof collabMembers !== 'undefined') {
          collabMembers.renderList(agentList, choices, _collab.draftAgents, locked || _collab.saving);
        } else if (typeof renderCollabAgentListFallback === 'function') {
          renderCollabAgentListFallback(agentList, choices, _collab.draftAgents, locked || _collab.saving);
        }
      }

      const saveBtn = document.getElementById('btn-collab-save');
      if (saveBtn) {
        saveBtn.disabled = locked || _collab.saving || (_collab.draftMode !== 'off' && !_collab.draftAgents.size);
        saveBtn.textContent = _collab.saving ? '保存中...' : '保存协作设置';
      }

      const countEl = document.getElementById('collab-task-count');
      if (countEl) countEl.textContent = tasks.length ? String(tasks.length) : '';
      const taskList = document.getElementById('collab-task-list');
      if (taskList) {
        if (!tasks.length) {
          taskList.innerHTML = '<div class="text-xs text-slate-500 text-center py-4">暂无委派任务</div>';
        } else {
          taskList.innerHTML = renderCollabSummaryBar(tasks) + renderCollabGroupedTasks(
            tasks, Boolean(data?.owner), _collab.openReworkTid, _collab.groupOpenState, collabLinks.detail());
          collabLinks.focusDetail(taskList);
        }
      }
    }

    function renderCollabAll() {
      ensureCollabMounts();
      const visible = _collabSupported();
      renderCollabToolbarButton(_collab.data, visible);
      collabLinks.render(visible ? _collab.data : null);
      if (_collab.modalOpen) renderCollabModal();
    }

    function _scheduleCollabPoll() {
      if (_collab.pollTimer) {
        clearTimeout(_collab.pollTimer);
        _collab.pollTimer = null;
      }
      if (!_collabSupported() || document.visibilityState === 'hidden') return;
      const tasks = Array.isArray(_collab.data?.tasks) ? _collab.data.tasks : [];
      const hasActive = tasks.some(collabIsActiveTask) || collabLinks.live();
      const isEnabled = Boolean(_collab.data?.owner && _collab.data?.mode && _collab.data.mode !== 'off');
      if (!_collab.modalOpen && !hasActive && !isEnabled && !_collab.data?.child) return;
      const delay = hasActive ? 2500 : _collab.modalOpen ? 4000 : isEnabled ? 6000 : 15000;
      _collab.pollTimer = setTimeout(() => {
        _collab.pollTimer = null;
        fetchCollabStatus({ compact: !_collab.modalOpen, keepDraft: true });
      }, delay);
    }

    async function fetchCollabStatus({ compact = false, keepDraft = false } = {}) {
      if (!_collabSupported()) {
        _collab.data = null;
        renderCollabAll();
        return;
      }
      if (_collab.loading) {
        _collab.refreshPending = true;
        return;
      }
      const reqKey = _collabSessionKey();
      _collab.loading = true;
      try {
        const qs = new URLSearchParams({
          profile: state.currentProfile,
          session_id: state.currentSessionId,
          compact: compact ? 'true' : 'false',
        });
        const res = await apiFetch(`/api/collaboration?${qs.toString()}`, { credentials: 'same-origin' });
        if (reqKey !== _collabSessionKey()) return;
        if (res.status === 401) {
          closeCollabModal();
          if (typeof showAuthOverlay === 'function') showAuthOverlay();
          return;
        }
        if (res.status === 404) {
          _collab.data = null;
          renderCollabAll();
          return;
        }
        const data = await res.json().catch(() => null);
        if (!res.ok || !data || reqKey !== _collabSessionKey()) return;
        _collab.compact = compact;
        _collab.data = data;
        if (!keepDraft) _syncDraftFromData(data);
        renderCollabAll();
      } catch (_) {
        // Ignore transient network errors during background polling
      } finally {
        _collab.loading = false;
        if (_collab.refreshPending) {
          _collab.refreshPending = false;
          fetchCollabStatus({ compact: !_collab.modalOpen, keepDraft: false });
        } else _scheduleCollabPoll();
      }
    }

    async function saveCollabSettings() {
      if (!_collabSupported() || _collab.saving) return;
      _setCollabError('');
      const agents = _collab.draftMode === 'off' ? [] : Array.from(_collab.draftAgents);
      if (_collab.draftMode !== 'off' && !agents.length) {
        _setCollabError(COLLAB_ERROR_MAP.accounts);
        return;
      }
      const reqKey = _collabSessionKey();
      _collab.saving = true;
      renderCollabModal();
      try {
        const payload = {
          profile: state.currentProfile,
          session_id: state.currentSessionId,
          mode: _collab.draftMode,
          strategy: _collab.draftStrategy,
          agents,
        };
        if (typeof collabMembers !== 'undefined') {
          payload.members = collabMembers.buildPayload(agents);
        }
        const res = await apiFetch('/api/collaboration/settings', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify(payload),
        });
        if (res.status === 401) {
          closeCollabModal();
          if (typeof showAuthOverlay === 'function') showAuthOverlay();
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          _setCollabError(collabFormatError(data.detail));
          return;
        }
        if (reqKey !== _collabSessionKey()) return;
        _collab.compact = false;
        _collab.data = data;
        _syncDraftFromData(data);
        renderCollabAll();
        if (typeof showToast === 'function') {
          showToast(data.mode === 'off' ? '已关闭当前会话协作' : '已保存协作设置');
        }
      } catch (err) {
        _setCollabError(collabFormatError(err && err.message));
      } finally {
        _collab.saving = false;
        renderCollabModal();
        _scheduleCollabPoll();
      }
    }

    async function runCollabTaskAction(tid, action, instruction = '') {
      if (!_collabSupported() || !tid) return;
      const body = {
        profile: state.currentProfile,
        session_id: state.currentSessionId,
        action,
      };
      if (action === 'revise') {
        const clean = String(instruction || '').trim();
        if (!clean) {
          if (typeof showToast === 'function') showToast('请输入返工说明', true);
          return;
        }
        body.instruction = clean;
        body.key = `ui-rev-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      try {
        const res = await apiFetch(`/api/collaboration/tasks/${encodeURIComponent(tid)}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify(body),
        });
        if (res.status === 401) {
          closeCollabModal();
          if (typeof showAuthOverlay === 'function') showAuthOverlay();
          return;
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          const msg = collabFormatError(data.detail);
          if (typeof showToast === 'function') showToast(msg, true);
          return;
        }
        if (action === 'revise') _collab.openReworkTid = '';
        const toastMap = {
          approve: '已批准任务委派',
          cancel: '已请求停止任务',
          accept: '已验收通过',
          revise: '已提交返工要求',
        };
        if (typeof showToast === 'function' && toastMap[action]) showToast(toastMap[action]);
        await fetchCollabStatus({ compact: !_collab.modalOpen, keepDraft: true });
      } catch (err) {
        if (typeof showToast === 'function') showToast(collabFormatError(err && err.message), true);
      }
    }

    async function openCollabModal() {
      const modal = document.getElementById('collab-modal');
      if (!modal || !_collabSupported()) return;
      const peers = document.getElementById('collab-peers');
      if (peers) peers.replaceChildren();
      _collab.modalOpen = true;
      _collab.activeTab = '';
      _collab.openReworkTid = '';
      _setCollabError('');
      modal.classList.remove('hidden');
      renderCollabModal();
      await fetchCollabStatus({ compact: false, keepDraft: false });
    }

    function closeCollabModal() {
      const modal = document.getElementById('collab-modal');
      if (modal) modal.classList.add('hidden');
      _collab.modalOpen = false;
      collabLinks.clearDetail();
      _collab.openReworkTid = '';
      _scheduleCollabPoll();
    }

    function _jumpToParentSession() {
      const p = _collab.data?.parent;
      if (!p || !p.profile || !p.session_id) return;
      closeCollabModal();
      if (typeof navigateToProfileSession === 'function') {
        navigateToProfileSession(p.profile, p.session_id, { title: p.title || '', workdir: p.workdir || '' });
      }
    }

    function _scheduleCollapseAgyLogs() {
      if (_collab.collapseRaf !== null) return;
      const run = () => {
        _collab.collapseRaf = null;
        collapseAgyCollabMessages();
      };
      if (typeof requestAnimationFrame === 'function') {
        _collab.collapseRaf = requestAnimationFrame(run);
      } else {
        _collab.collapseRaf = setTimeout(run, 16);
      }
    }

    function _checkCollabSessionChanged() {
      const key = _collabSessionKey();
      if (key === _collab.lastKey) return;
      _collab.lastKey = key;
      document.querySelector?.('dialog.collab-preview')?.close();
      if (_collab.modalOpen) closeCollabModal();
      _collab.data = null;
      _collab.openReworkTid = '';
      _collab.groupOpenState = new Map();
      if (typeof collabMembers !== 'undefined') collabMembers.resetState();
      renderCollabAll();
      if (_collabSupported()) {
        fetchCollabStatus({ compact: !_collab.modalOpen, keepDraft: false });
      }
    }

    function initCollaborationUi() {
      ensureCollabMounts();
      collabLinks.init();
      if (typeof collabMembers !== 'undefined') {
        collabMembers.init({ clearError: _setCollabError, rerender: renderCollabModal });
      }

      document.addEventListener('click', (e) => {
        const target = e.target;
        if (!target || !target.closest) return;

        if (target.closest('#btn-collab') || target.closest('[data-collab-open-modal="1"]')) {
          openCollabModal();
          return;
        }
        if (target.closest('#btn-collab-close') || target === document.getElementById('collab-modal')) {
          closeCollabModal();
          return;
        }
        if (target.closest('#btn-collab-refresh')) {
          fetchCollabStatus({ compact: false, keepDraft: true });
          return;
        }
        if (target.closest('#btn-collab-save')) {
          saveCollabSettings();
          return;
        }
        if (target.closest('#btn-collab-goto-parent') || target.closest('[data-collab-goto-parent="1"]')) {
          _jumpToParentSession();
          return;
        }
        const tabBtn = target.closest('[data-collab-tab]');
        if (tabBtn) {
          _collab.activeTab = tabBtn.getAttribute('data-collab-tab') || 'tasks';
          if (_collab.activeTab === 'settings') collabLinks.clearDetail();
          renderCollabModal();
          return;
        }
        const modeBtn = target.closest('.collab-mode-btn');
        if (modeBtn && !modeBtn.disabled) {
          _collab.draftMode = modeBtn.getAttribute('data-collab-mode') || 'off';
          _setCollabError('');
          renderCollabModal();
          return;
        }
        if (collabLinks.handle(target)) return;
        const actBtn = target.closest('[data-collab-act]');
        if (actBtn) {
          runCollabTaskAction(actBtn.getAttribute('data-tid') || '', actBtn.getAttribute('data-collab-act') || '');
          return;
        }
        const rwToggle = target.closest('[data-collab-rework-toggle]');
        if (rwToggle) {
          const tid = rwToggle.getAttribute('data-collab-rework-toggle') || '';
          _collab.openReworkTid = _collab.openReworkTid === tid ? '' : tid;
          renderCollabModal();
          return;
        }
        const rwSubmit = target.closest('[data-collab-rework-submit]');
        if (rwSubmit) {
          const tid = rwSubmit.getAttribute('data-collab-rework-submit') || '';
          const input = document.querySelector(`[data-collab-rework-input="${CSS.escape(tid)}"]`);
          runCollabTaskAction(tid, 'revise', input ? input.value : '');
          return;
        }
        if (target.closest('button, textarea, input, a')) return;
      });

      document.addEventListener('toggle', (e) => {
        const el = e.target;
        if (!el.matches || !el.matches('details.collab-group-card')) return;
        if (String(el.open) === el.dataset.renderOpen) return;
        el.dataset.renderOpen = String(el.open);
        _collab.groupOpenState.set(el.dataset.collabGroupKey, el.open);
      }, true);

      document.addEventListener('change', (e) => {
        if (e.target?.id === 'collab-strategy' && !e.target.disabled) {
          _collab.draftStrategy = e.target.value;
          _setCollabError('');
          renderCollabModal();
          return;
        }
        const cb = e.target && e.target.closest ? e.target.closest('[data-collab-agent]') : null;
        if (!cb) return;
        const name = cb.getAttribute('data-collab-agent') || '';
        if (cb.checked) _collab.draftAgents.add(name);
        else _collab.draftAgents.delete(name);
        _setCollabError('');
        renderCollabModal();
      });

      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible' && _collabSupported()) {
          fetchCollabStatus({ compact: !_collab.modalOpen, keepDraft: true });
        } else {
          _scheduleCollabPoll();
        }
      });

      if (els.chatList && typeof MutationObserver !== 'undefined') {
        const obs = new MutationObserver(() => _scheduleCollapseAgyLogs());
        obs.observe(els.chatList, { childList: true, subtree: true, characterData: true });
      }

      setInterval(_checkCollabSessionChanged, 500);
      _checkCollabSessionChanged();
      _scheduleCollapseAgyLogs();
    }

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', initCollaborationUi, { once: true });
    } else {
      initCollaborationUi();
    }
