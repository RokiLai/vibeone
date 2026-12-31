    // =========================================================================
    // Home View State, Per-Tab/Account Persistence & WS Protocol Coordination
    // =========================================================================
    const HOME_VIEW_STORAGE_KEY = 'vibeone_tab_view_v2';
    const LEGACY_VIEW_STORAGE_KEY = 'vibeone_client_view_v1';

    function _emptyTabView() {
      return { mode: 'home', profile: '', session_id: '', byProfile: {} };
    }

    function _readLegacyViewV1() {
      for (const store of [window.sessionStorage, window.localStorage]) {
        try {
          const raw = store?.getItem(LEGACY_VIEW_STORAGE_KEY);
          if (!raw) continue;
          const obj = JSON.parse(raw);
          if (!obj || typeof obj !== 'object') continue;
          const profile = typeof obj.profile === 'string' ? obj.profile.trim() : '';
          const sid = typeof obj.session_id === 'string' ? obj.session_id.trim() : '';
          if (!profile && !sid) continue;
          const mode = sid ? 'session' : 'home';
          const byProfile = profile ? { [profile]: { mode, session_id: sid } } : {};
          return { mode, profile, session_id: sid, byProfile };
        } catch (_) {}
      }
      return null;
    }

    function _removeLegacyViewV1() {
      try { window.sessionStorage?.removeItem(LEGACY_VIEW_STORAGE_KEY); } catch (_) {}
      try { window.localStorage?.removeItem(LEGACY_VIEW_STORAGE_KEY); } catch (_) {}
    }

    function readTabViewState() {
      try {
        const raw = window.sessionStorage?.getItem(HOME_VIEW_STORAGE_KEY);
        if (raw) {
          const obj = JSON.parse(raw);
          if (obj && typeof obj === 'object') {
            const byProfile = {};
            if (obj.byProfile && typeof obj.byProfile === 'object') {
              Object.entries(obj.byProfile).forEach(([prof, entry]) => {
                if (!prof || !entry || typeof entry !== 'object') return;
                const m = entry.mode === 'session' && entry.session_id ? 'session' : 'home';
                byProfile[prof] = { mode: m, session_id: m === 'session' ? String(entry.session_id) : '' };
              });
            }
            const profile = typeof obj.profile === 'string' ? obj.profile : '';
            const sid = typeof obj.session_id === 'string' ? obj.session_id : '';
            const mode = obj.mode === 'session' && sid ? 'session' : 'home';
            return { mode, profile, session_id: mode === 'session' ? sid : '', byProfile };
          }
        }
      } catch (_) {}
      const migrated = _readLegacyViewV1();
      if (migrated) return migrated;
      return _emptyTabView();
    }

    function getSavedProfileView(profile) {
      const prof = String(profile || '').trim();
      if (!prof) return { mode: 'home', session_id: '' };
      if (state.lastSessionByProfile && state.lastSessionByProfile.has(prof)) {
        const sid = String(state.lastSessionByProfile.get(prof) || '').trim();
        return sid ? { mode: 'session', session_id: sid } : { mode: 'home', session_id: '' };
      }
      const tab = readTabViewState();
      const hit = tab.byProfile[prof];
      if (hit && hit.mode === 'session' && hit.session_id) {
        return { mode: 'session', session_id: hit.session_id };
      }
      if (tab.profile === prof && tab.mode === 'session' && tab.session_id) {
        return { mode: 'session', session_id: tab.session_id };
      }
      return { mode: 'home', session_id: '' };
    }

    function persistTabViewState(opts = {}) {
      const mode = opts.mode || (state.viewMode === 'session' && state.currentSessionId ? 'session' : 'home');
      const profile = typeof opts.profile === 'string' ? opts.profile : (state.currentProfile || '');
      const sessionId = mode === 'session'
        ? (typeof opts.session_id === 'string' ? opts.session_id : (state.currentSessionId || ''))
        : '';
      const effectiveMode = mode === 'session' && sessionId ? 'session' : 'home';
      const prev = readTabViewState();
      const byProfile = Object.assign({}, prev.byProfile);
      if (profile) {
        byProfile[profile] = {
          mode: effectiveMode,
          session_id: effectiveMode === 'session' ? sessionId : '',
        };
        if (state.lastSessionByProfile) {
          if (effectiveMode === 'session') state.lastSessionByProfile.set(profile, sessionId);
          else state.lastSessionByProfile.delete(profile);
        }
      }
      const payload = JSON.stringify({
        mode: effectiveMode,
        profile,
        session_id: effectiveMode === 'session' ? sessionId : '',
        byProfile,
      });
      try { window.sessionStorage?.setItem(HOME_VIEW_STORAGE_KEY, payload); } catch (_) {}
      _removeLegacyViewV1();
    }

    function clearTabViewState() {
      try { window.sessionStorage?.removeItem(HOME_VIEW_STORAGE_KEY); } catch (_) {}
      _removeLegacyViewV1();
    }

    function syncStateBeforeForceReload() {
      const wsWorkspace = typeof window !== 'undefined' ? window.VibeAccountWorkspace : null;
      if (wsWorkspace && typeof wsWorkspace.preserveTarget === 'function') {
        wsWorkspace.preserveTarget();
      }
      const saved = readTabViewState();
      const activeSid = String(state.switchingToSessionId || state.currentSessionId || '').trim();
      const activeProf = String(
        state.switchingToProfile || state.currentProfile || (wsWorkspace?.cloud ? 'muse' : '') || saved.profile || ''
      ).trim();
      if ((state.viewMode === 'session' || state.switchingToView === 'session') && activeSid) {
        persistTabViewState({ mode: 'session', profile: activeProf, session_id: activeSid });
      } else if (state.viewMode === 'home' && !activeSid && !state.pendingSessionOpen && state.switchingToView !== 'session') {
        persistTabViewState({ mode: 'home', profile: activeProf, session_id: '' });
      }
    }

    function buildSwitchProfileWsPayload(profile, sessionId = '') {
      const prof = String(profile || '').trim();
      const sid = String(sessionId || '').trim();
      if (sid) {
        return { type: 'switch_profile', profile: prof, view: 'session', session_id: sid };
      }
      return { type: 'switch_profile', profile: prof, view: 'home' };
    }

    function buildWsConnectParams() {
      const wsParams = new URLSearchParams();
      const saved = readTabViewState();
      const qs = typeof location !== 'undefined' && location.search ? new URLSearchParams(location.search) : null;
      const qsView = qs ? String(qs.get('view') || '').trim().toLowerCase() : '';
      let targetProfile = state.switchingToProfile || state.currentProfile || saved.profile || '';
      let targetSession = '';
      let mode = 'home';

      const deepSid = typeof pushState !== 'undefined' ? String(pushState.pendingDeepLinkSid || '').trim() : '';
      const deepProf = typeof pushState !== 'undefined' ? String(pushState.pendingDeepLinkProfile || '').trim() : '';
      const savedMatchesTarget = !targetProfile || !saved.profile || saved.profile === targetProfile;
      const savedSessionForTarget = savedMatchesTarget
        ? (saved.mode === 'session' ? saved.session_id : '')
        : (targetProfile && saved.byProfile?.[targetProfile]?.mode === 'session' ? saved.byProfile[targetProfile].session_id : '');
      const cleanPath = (typeof location !== 'undefined' && location.pathname) || '/';

      if (deepSid) {
        pushState.pendingDeepLinkSid = '';
        pushState.pendingDeepLinkProfile = '';
        targetProfile = deepProf || '';
        targetSession = deepSid;
        mode = 'session';
        state.viewMode = 'session';
        state.currentProfile = targetProfile;
        state.currentSessionId = '';
        state.switchingToSessionId = targetSession;
        state.switchingToProfile = targetProfile;
        state.switchingToView = 'session';
        state.pendingSessionOpen = true;
        applyHomeViewChrome(false);
        persistTabViewState({ mode: 'session', profile: targetProfile, session_id: targetSession });
        try { history.replaceState(null, '', cleanPath); } catch (_) {}
      } else if (deepProf) {
        pushState.pendingDeepLinkProfile = '';
        targetProfile = deepProf;
        state.currentProfile = deepProf;
        const profView = qsView === 'home' ? { mode: 'home', session_id: '' } : getSavedProfileView(deepProf);
        mode = profView.mode === 'session' && profView.session_id ? 'session' : 'home';
        targetSession = mode === 'session' ? profView.session_id : '';
        state.viewMode = mode;
        state.currentSessionId = '';
        state.switchingToProfile = deepProf;
        state.switchingToSessionId = targetSession;
        state.switchingToView = mode;
        state.pendingSessionOpen = mode === 'session';
        applyHomeViewChrome(mode !== 'session');
        persistTabViewState({ mode, profile: deepProf, session_id: targetSession });
        try { history.replaceState(null, '', cleanPath); } catch (_) {}
      } else if (qsView === 'home') {
        mode = 'home';
        targetSession = '';
        state.viewMode = 'home';
        state.currentSessionId = '';
        applyHomeViewChrome(true);
        persistTabViewState({ mode: 'home', profile: targetProfile, session_id: '' });
        try { history.replaceState(null, '', cleanPath); } catch (_) {}
      } else if (state.viewMode === 'session' && (state.switchingToSessionId || state.currentSessionId)) {
        mode = 'session';
        targetSession = state.switchingToSessionId || state.currentSessionId;
      } else if (state.viewMode !== 'home' && savedSessionForTarget) {
        mode = 'session';
        targetSession = savedSessionForTarget;
      } else if (!state.booted && savedSessionForTarget && state.switchingToView !== 'home') {
        mode = 'session';
        targetSession = savedSessionForTarget;
        state.viewMode = 'session';
      } else {
        mode = 'home';
        targetSession = '';
      }

      if (mode === 'session' && !targetSession) mode = 'home';
      wsParams.set('view', mode);
      if (targetProfile) wsParams.set('profile', targetProfile);
      if (mode === 'session' && targetSession) wsParams.set('session', targetSession);
      return { wsParams, mode, targetProfile, targetSession };
    }

    function applyHomeViewChrome(isHome) {
      const appEl = document.getElementById('app');
      if (appEl) {
        appEl.classList.toggle('is-home-view', Boolean(isHome));
        appEl.dataset.viewMode = isHome ? 'home' : 'session';
      }
      const homeEl = els.homeView || document.getElementById('home-view');
      if (homeEl) homeEl.classList.toggle('hidden', !isHome);
      const sidebarHomeBtn = els.btnSidebarHome || document.getElementById('btn-sidebar-home');
      if (sidebarHomeBtn) {
        sidebarHomeBtn.classList.toggle('is-active', Boolean(isHome));
        if (isHome) sidebarHomeBtn.setAttribute('aria-current', 'page');
        else sidebarHomeBtn.removeAttribute('aria-current');
      }
      const pickDirBtn = els.btnHomePickDir || document.getElementById('btn-home-pick-dir');
      if (pickDirBtn) {
        const isMuse = Boolean(window.VibeAccountWorkspace?.cloud) || state.currentBackend === 'muse';
        pickDirBtn.classList.toggle('hidden', isMuse);
      }
    }

    function markPendingSessionOpen(targetSessionId = '', targetProfile = '') {
      state.switchingToView = 'session';
      state.pendingSessionOpen = true;
      if (targetSessionId) state.switchingToSessionId = targetSessionId;
      if (targetProfile) state.switchingToProfile = targetProfile;
    }

    function enterSessionView() {
      state.viewMode = 'session';
      state.switchingToView = '';
      applyHomeViewChrome(false);
    }

    function enterHomeView(opts = {}) {
      const preserveCache = opts.preserveCache !== false;
      const sendWsAction = Boolean(opts.sendWsAction);
      const persist = opts.persist !== false;

      if (preserveCache && state.currentSessionId && typeof cacheCurrentSessionView === 'function') {
        cacheCurrentSessionView();
      }
      state.viewMode = 'home';
      state.pendingSessionOpen = false;
      state.switchingToSessionId = '';
      state.switchingToProfile = '';
      state.switchingToView = sendWsAction ? 'home' : '';
      if (typeof opts.profile === 'string' && opts.profile) {
        state.currentProfile = opts.profile;
      }
      state.currentSessionId = '';
      state.currentWorkdir = '';
      state.isBusy = false;
      if (els.busyBadge) els.busyBadge.classList.add('hidden');
      if (typeof renderTypingIndicator === 'function') renderTypingIndicator('');
      if (typeof updateComposerActionButton === 'function') updateComposerActionButton();
      if (state.pendingPermissions && typeof state.pendingPermissions.clear === 'function') {
        state.pendingPermissions.clear();
      }
      if (typeof renderPermissions === 'function') renderPermissions();
      if (typeof clearQueuedPrompts === 'function') clearQueuedPrompts();
      if (typeof clearQuotedReply === 'function') clearQuotedReply();
      if (typeof resetChatCanvasForHome === 'function') resetChatCanvasForHome();
      if (typeof applyUsage === 'function') applyUsage(null);
      if (typeof collabLinks !== 'undefined' && collabLinks && typeof collabLinks.render === 'function') {
        collabLinks.render(null);
      }
      if (els.sessionTitle) els.sessionTitle.textContent = 'VibeOne';
      applyHomeViewChrome(true);
      if (persist) persistTabViewState({ mode: 'home', profile: state.currentProfile || '', session_id: '' });
      if (typeof renderSidebarSessions === 'function') renderSidebarSessions({ force: true });
      if (sendWsAction && typeof sendWs === 'function') {
        if (!sendWs({ type: 'go_home' })) {
          state.switchingToView = '';
        }
      }
    }

    function goHome() {
      const alreadyHome =
        state.viewMode === 'home' &&
        !state.currentSessionId &&
        !state.switchingToSessionId &&
        !state.pendingSessionOpen &&
        !state.switchingToProfile;
      enterHomeView({ sendWsAction: !alreadyHome, preserveCache: true, persist: true });
    }

    function applyHomeGlobalStatus(s) {
      if (!s || typeof s !== 'object') return;
      const prevBgBusy = state.bgBusyCount;
      const prevBgPerm = state.bgPermCount;
      const bgBusy = Number(s.bg_busy_count ?? state.bgBusyCount ?? 0);
      const bgPerm = Number(s.bg_perm_count ?? state.bgPermCount ?? 0);
      state.bgBusyCount = bgBusy;
      state.bgPermCount = bgPerm;
      if (s.unread_summary && typeof applyUnreadSummary === 'function') {
        applyUnreadSummary(s.unread_summary);
      }
      if (els.bgTasksBadge) {
        if (bgPerm > 0) {
          els.bgTasksBadge.className = 'text-[10px] px-1.5 py-0 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/35 shrink-0 inline-flex items-center gap-1 active:scale-95 transition';
          els.bgTasksBadge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-amber-400 animate-soft-pulse"></span><span>待确认 ${bgPerm}</span>`;
        } else if (bgBusy > 0) {
          els.bgTasksBadge.className = 'text-[10px] px-1.5 py-0 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/35 shrink-0 inline-flex items-center gap-1 active:scale-95 transition';
          els.bgTasksBadge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-indigo-400 animate-soft-pulse"></span><span>后台 ${bgBusy}</span>`;
        } else {
          els.bgTasksBadge.className = 'hidden';
          els.bgTasksBadge.innerHTML = '';
        }
      }
      if (typeof s.connected === 'boolean' && els.connDot) {
        els.connDot.className = `w-2 h-2 rounded-full shrink-0 ${s.connected ? 'bg-emerald-400' : 'bg-rose-500'}`;
      }
      if (typeof s.current_profile === 'string' && s.current_profile) {
        const changed = state.currentProfile && state.currentProfile !== s.current_profile;
        state.currentProfile = s.current_profile;
        if (typeof s.current_profile_email === 'string') state.currentProfileEmail = s.current_profile_email;
        if (typeof renderProfileHeader === 'function') renderProfileHeader();
        if (typeof renderProfileList === 'function') renderProfileList();
        if (changed) {
          if (typeof resetFullTextSearchState === 'function') resetFullTextSearchState({ retrigger: true });
          if (typeof loadProfiles === 'function') loadProfiles();
        }
      }
      if (typeof s.backend === 'string' && s.backend) {
        state.currentBackend = s.backend;
      } else if (state.currentProfile && typeof getProfileBackend === 'function') {
        state.currentBackend = getProfileBackend(state.currentProfile);
      }
      if (typeof s.general_workdir === 'string' && s.general_workdir) {
        state.generalWorkdir = s.general_workdir;
      }
      if (els.headerError) {
        if (s.last_error) {
          els.headerError.textContent = `· ${s.last_error}`;
          els.headerError.classList.remove('hidden');
        } else {
          els.headerError.classList.add('hidden');
        }
      }
      applyHomeViewChrome(true);
      if ((prevBgBusy !== bgBusy || prevBgPerm !== bgPerm) && typeof loadSidebarSessions === 'function') {
        loadSidebarSessions();
      }
    }

    function _isMuseSnapshot(snap) {
      return Boolean(
        (typeof window !== 'undefined' && window.VibeAccountWorkspace?.cloud) ||
        (snap && (snap.backend === 'muse' || snap.current_profile === 'muse'))
      );
    }

    function shouldIgnoreSnapshotForHome(snap, isInitialWsSnap = false, requestedSession = '') {
      const isMuse = _isMuseSnapshot(snap);
      if (isMuse && isInitialWsSnap && requestedSession && snap && snap.session_id && snap.session_id !== requestedSession) {
        const expectedSid = state.switchingToSessionId || state.currentSessionId || requestedSession;
        if (expectedSid === requestedSession) {
          handleWsViewState({
            mode: 'home',
            current_profile: 'muse',
            backend: 'muse',
            connected: Boolean(snap.connected ?? true),
            reason: 'invalid',
            session_id: requestedSession,
          });
          return true;
        }
      }
      if (typeof isStaleSwitchSnapshot === 'function' && isStaleSwitchSnapshot(snap)) return true;
      if (state.switchingToView === 'home') return true;
      if (
        state.viewMode === 'home' &&
        !state.switchingToSessionId &&
        !state.pendingSessionOpen &&
        state.switchingToView !== 'session'
      ) {
        if (isMuse && isInitialWsSnap) {
          handleWsViewState({
            mode: 'home',
            current_profile: 'muse',
            backend: 'muse',
            connected: Boolean(snap && (snap.connected ?? true)),
            reason: '',
          });
        }
        return true;
      }
      return false;
    }

    function handleWsViewState(vs) {
      if (!vs || typeof vs !== 'object') return;
      if (vs.mode !== 'home') return;
      const reason = String(vs.reason || '').trim();
      const targetProf = String(vs.current_profile || '').trim();
      const eventSid = String(vs.session_id || '').trim();

      if (reason === 'invalid' || reason === 'removed') {
        if (eventSid && state.viewMode === 'session') {
          const activeSid = state.switchingToSessionId || state.currentSessionId;
          if (activeSid && eventSid !== activeSid) return;
        }
        state.switchingToProfile = '';
        state.switchingToSessionId = '';
        state.switchingToView = '';
        state.pendingSessionOpen = false;
        enterHomeView({
          reason,
          sendWsAction: false,
          preserveCache: false,
          profile: targetProf || state.currentProfile,
          persist: true,
        });
        applyHomeGlobalStatus(vs);
        if (reason === 'invalid' && typeof showToast === 'function') {
          showToast('目标会话不存在或已不可用', true);
        }
      } else {
        if (state.switchingToProfile && targetProf && targetProf !== state.switchingToProfile) return;
        if (state.switchingToSessionId || state.pendingSessionOpen || state.switchingToView === 'session') return;
        state.switchingToProfile = '';
        state.switchingToView = '';
        enterHomeView({
          reason: '',
          sendWsAction: false,
          preserveCache: state.viewMode !== 'home',
          profile: targetProf || state.currentProfile,
          persist: true,
        });
        applyHomeGlobalStatus(vs);
      }

      if (typeof loadSidebarSessions === 'function') {
        loadSidebarSessions(state.sessionsLoaded === false && (typeof isSidebarSessionsVisible === 'function' ? isSidebarSessionsVisible() : true));
      }
      if (typeof pushState !== 'undefined' && (pushState.pendingDeepLinkSid || pushState.pendingDeepLinkProfile)) {
        const nextSid = pushState.pendingDeepLinkSid;
        const nextProfile = pushState.pendingDeepLinkProfile;
        pushState.pendingDeepLinkSid = '';
        pushState.pendingDeepLinkProfile = '';
        try { history.replaceState(null, '', '/'); } catch (_) {}
        if (typeof handleOpenSessionDeepLink === 'function') {
          handleOpenSessionDeepLink(nextSid, nextProfile);
        }
      }
    }

    function onLocalSessionRemoved(sessionId) {
      if (sessionId && (sessionId === state.currentSessionId || sessionId === state.switchingToSessionId)) {
        enterHomeView({ reason: 'removed', sendWsAction: false, preserveCache: false, persist: true });
      } else if (typeof renderSidebarSessions === 'function') {
        renderSidebarSessions();
      }
    }

    function onLocalWorkdirRemoved(cwd) {
      if (cwd && state.currentWorkdir && normalizeDirKey(cwd) === normalizeDirKey(state.currentWorkdir)) {
        enterHomeView({ reason: 'removed', sendWsAction: false, preserveCache: false, persist: true });
      } else if (typeof renderSidebarSessions === 'function') {
        renderSidebarSessions();
      }
    }

    function onLocalSessionsArchived(sessionIds) {
      const list = Array.isArray(sessionIds) ? sessionIds : [];
      if (list.includes(state.currentSessionId) || list.includes(state.switchingToSessionId)) {
        enterHomeView({ reason: 'removed', sendWsAction: false, preserveCache: false, persist: true });
      }
    }
