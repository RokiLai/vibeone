    // =========================================================================
    // WebSocket Lifecycle (Heartbeat + Pong Timeout + Mobile/Network Recovery)
    // =========================================================================
    const WS_HEARTBEAT_INTERVAL = 20000;
    const WS_PONG_TIMEOUT = 4000;
    const WS_WAKE_PONG_TIMEOUT = 2500;
    const WS_CONNECT_TIMEOUT = 8000;
    const WS_RECONNECT_BASE = 1000;
    const WS_RECONNECT_MAX = 30000;
    const WS_STABLE_MS = 15000;

    function clearWsTimers() {
      if (state.heartbeatTimer) { clearInterval(state.heartbeatTimer); state.heartbeatTimer = null; }
      if (state.pongTimer) { clearTimeout(state.pongTimer); state.pongTimer = null; }
      if (state.connectTimer) { clearTimeout(state.connectTimer); state.connectTimer = null; }
      if (state.stableTimer) { clearTimeout(state.stableTimer); state.stableTimer = null; }
    }

    function isAuthRequired() {
      return state.manualClose || !els.authOverlay.classList.contains('hidden');
    }

    function forceReconnectWs(reason = 'manual') {
      if (isAuthRequired()) return;
      if (typeof VibeTelemetry !== 'undefined') {
        VibeTelemetry.track('ws_reconnect', { reason }, { cat: 'ws', level: 'warn' });
      }
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
      clearWsTimers();
      state.reconnectDelay = 1000;

      const oldWs = state.ws;
      state.ws = null;
      if (oldWs) {
        oldWs.onopen = null;
        oldWs.onmessage = null;
        oldWs.onerror = null;
        oldWs.onclose = null;
        try { oldWs.close(); } catch (_) {}
      }
      connectWs();
    }

    function probeWsHealth(timeoutMs = WS_PONG_TIMEOUT) {
      if (isAuthRequired()) return;
      const ws = state.ws;
      if (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING) {
        forceReconnectWs();
        return;
      }
      if (ws.readyState === WebSocket.CONNECTING) {
        return;
      }
      try {
        ws.send(JSON.stringify({ type: 'ping' }));
      } catch (_) {
        forceReconnectWs('ping_send_failed');
        return;
      }
      if (state.pongTimer) clearTimeout(state.pongTimer);
      state.pongTimer = setTimeout(() => {
        state.pongTimer = null;
        if (state.ws === ws) {
          forceReconnectWs('pong_timeout');
        }
      }, timeoutMs);
    }

    function ensureWsAlive(strictProbe = false) {
      if (isAuthRequired()) return;
      const ws = state.ws;
      if (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING) {
        clearTimeout(state.reconnectTimer);
        state.reconnectTimer = null;
        state.reconnectDelay = 1000;
        connectWs();
        return;
      }
      if (ws.readyState === WebSocket.OPEN && strictProbe) {
        probeWsHealth(WS_WAKE_PONG_TIMEOUT);
      }
    }

    function sendWs(obj) {
      let payload = obj;
      if (typeof VibeTelemetry !== 'undefined' && obj && typeof obj === 'object') {
        const actionType = String(obj.type || '');
        const traceId = obj.trace_id || VibeTelemetry.getActiveTraceId() || VibeTelemetry.startTrace(`ws:${actionType}`);
        payload = { ...obj, trace_id: traceId };
        if (actionType && actionType !== 'ping' && actionType !== 'client_visibility') {
          const meta = { type: actionType };
          if (obj.session_id) meta.target_sid = String(obj.session_id).slice(0, 64);
          if (obj.profile) meta.target_profile = String(obj.profile).slice(0, 48);
          if (typeof obj.text === 'string') meta.text_len = obj.text.length;
          if (Array.isArray(obj.images) && obj.images.length) meta.images = obj.images.length;
          if (obj.model_id) meta.model_id = String(obj.model_id).slice(0, 64);
          if (obj.mode_id) meta.mode_id = String(obj.mode_id).slice(0, 48);
          VibeTelemetry.track('ws_send', meta, { cat: 'behavior', level: 'info', traceId });
        }
      }
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        try {
          state.ws.send(JSON.stringify(payload));
          return true;
        } catch (_) {
          forceReconnectWs('send_error');
        }
      } else {
        ensureWsAlive(false);
      }
      showToast('连接已断开，正在重连...', true);
      return false;
    }

    const VIEW_STORAGE_KEY = 'vibeone_client_view_v1';

    function readSavedView() {
      for (const store of [window.sessionStorage, window.localStorage]) {
        try {
          const raw = store?.getItem(VIEW_STORAGE_KEY);
          if (!raw) continue;
          const obj = JSON.parse(raw);
          if (obj && typeof obj === 'object' && (obj.profile || obj.session_id)) {
            return {
              profile: typeof obj.profile === 'string' ? obj.profile : '',
              session_id: typeof obj.session_id === 'string' ? obj.session_id : '',
            };
          }
        } catch (_) {}
      }
      return { profile: '', session_id: '' };
    }

    function persistCurrentView() {
      if (!state.currentProfile && !state.currentSessionId) return;
      const payload = JSON.stringify({
        profile: state.currentProfile || '',
        session_id: state.currentSessionId || '',
      });
      try { window.sessionStorage?.setItem(VIEW_STORAGE_KEY, payload); } catch (_) {}
      try { window.localStorage?.setItem(VIEW_STORAGE_KEY, payload); } catch (_) {}
    }

    function connectWs() {
      if (isAuthRequired()) return;
      if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) {
        return;
      }
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
      clearWsTimers();

      const saved = readSavedView();
      const wsParams = new URLSearchParams();
      const targetProfile = state.currentProfile || saved.profile;
      const targetSession = state.currentSessionId || saved.session_id;
      if (targetProfile) wsParams.set('profile', targetProfile);
      if (targetSession) wsParams.set('session', targetSession);
      if (typeof VibeTelemetry !== 'undefined') {
        wsParams.set('cid', VibeTelemetry.getClientId());
        wsParams.set('page_id', VibeTelemetry.getPageId());
      }
      const qs = wsParams.toString();
      const wsPath = `/ws${qs ? `?${qs}` : ''}`;
      els.connDot.className = 'w-2 h-2 rounded-full bg-amber-400 animate-soft-pulse shrink-0';

      const wsConnectStarted = typeof performance !== 'undefined' ? performance.now() : Date.now();
      const ws = openVibeSocket(wsPath);
      state.ws = ws;

      // Guard against hung CONNECTING sockets on flaky mobile networks
      state.connectTimer = setTimeout(() => {
        state.connectTimer = null;
        if (state.ws === ws && ws.readyState === WebSocket.CONNECTING) {
          forceReconnectWs('connect_timeout');
        }
      }, WS_CONNECT_TIMEOUT);

      ws.onopen = () => {
        if (state.ws !== ws) return;
        clearWsTimers();
        state.wsOpenedAt = Date.now();
        state.stableTimer = setTimeout(() => {
          state.stableTimer = null;
          if (state.ws === ws) state.reconnectDelay = WS_RECONNECT_BASE;
        }, WS_STABLE_MS);
        state.lastWsMessageAt = Date.now();
        if (typeof VibeTelemetry !== 'undefined') {
          const openMs = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - wsConnectStarted;
          VibeTelemetry.track('ws_open', { profile: targetProfile, sid: targetSession }, { cat: 'ws', durMs: openMs });
        }
        try {
          ws.send(JSON.stringify({ type: 'client_visibility', visible: document.visibilityState === 'visible' }));
        } catch (_) {}
        state.heartbeatTimer = setInterval(() => {
          if (document.visibilityState === 'visible' && state.ws === ws) {
            probeWsHealth(WS_PONG_TIMEOUT);
          }
        }, WS_HEARTBEAT_INTERVAL);
      };

      ws.onmessage = (ev) => {
        if (state.ws !== ws) return;
        state.lastWsMessageAt = Date.now();
        if (state.pongTimer) {
          clearTimeout(state.pongTimer);
          state.pongTimer = null;
        }

        let msg;
        try { msg = JSON.parse(ev.data); } catch (_) { return; }
        if (typeof VibeTelemetry !== 'undefined' && msg.type !== 'pong') {
          VibeTelemetry.noteWsMessage();
        }

        if (msg.type === 'pong') {
          return;
        } else if (msg.type === 'snapshot') {
          const snapStarted = typeof performance !== 'undefined' ? performance.now() : Date.now();
          const snap = msg.data || {};
          if (state.switchingToSessionId && (!snap.session_id || snap.session_id === state.switchingToSessionId)) {
            state.switchingToSessionId = '';
          }
          const prevSid = state.currentSessionId;
          const prevProfile = state.currentProfile;
          applyStatus(snap);
          if (state.currentProfile && state.currentSessionId && state.lastSessionByProfile) {
            state.lastSessionByProfile.set(state.currentProfile, state.currentSessionId);
          }
          persistCurrentView();
          applyUsage(snap.usage);
          const nextItems = Array.isArray(snap.items) ? snap.items : [];
          const nextTotal = Number(snap.total_items ?? nextItems.length);
          const nextOffset = Number(snap.items_offset ?? 0);
          const nextHasMore = Boolean(snap.has_more_items);
          const sameSession =
            prevSid &&
            snap.session_id === prevSid &&
            (!snap.current_profile || snap.current_profile === prevProfile);
          const hasSwitchPlaceholder = Boolean(document.getElementById('session-switch-placeholder'));
          const mergeSnapItem = (oi, ni) => {
            if (!oi || !ni.detail_deferred || oi.detail_deferred) return ni;
            if (ni.type === 'tool') return { ...oi, ...ni, args: oi.args, output: oi.output, detail_deferred: false };
            if (ni.type === 'thought' && String(oi.text || '').startsWith(String(ni.text || ''))) {
              return { ...oi, ...ni, text: oi.text, detail_deferred: false };
            }
            return ni;
          };
          const snapItemChanged = (oi, mi) => {
            if (!oi) return true;
            if (oi.type !== mi.type || String(oi.status || '') !== String(mi.status || '') || String(oi.title || '') !== String(mi.title || '') || String(oi.name || '') !== String(mi.name || '') || String(oi.kind || '') !== String(mi.kind || '')) return true;
            if (Boolean(oi.detail_deferred) !== Boolean(mi.detail_deferred)) return true;
            if (String(oi.text || '') !== String(mi.text || '') || String(oi.output || '') !== String(mi.output || '')) return true;
            return oi.args !== mi.args && JSON.stringify(oi.args ?? null) !== JSON.stringify(mi.args ?? null);
          };
          let unchanged = sameSession && !hasSwitchPlaceholder && nextTotal === state.totalItems && state.items.length >= nextItems.length;
          if (unchanged) {
            for (const ni of nextItems) {
              const oi = state.itemsById.get(ni.id);
              if (snapItemChanged(oi, mergeSnapItem(oi, ni))) { unchanged = false; break; }
            }
          }
          if (!unchanged) {
            const canMergeTail = sameSession && !hasSwitchPlaceholder && state.items.length > 0 && nextItems.length > 0 && state.itemsById.has(nextItems[0].id);
            if (canMergeTail) {
              state.totalItems = nextTotal;
              const idxById = new Map();
              for (let idx = 0; idx < state.items.length; idx++) idxById.set(state.items[idx].id, idx);
              for (const ni of nextItems) {
                const oi = state.itemsById.get(ni.id);
                const merged = mergeSnapItem(oi, ni);
                if (!oi) {
                  state.itemsById.set(merged.id, merged);
                  idxById.set(merged.id, state.items.length);
                  state.items.push(merged);
                  createOrUpdateItemDom(merged);
                } else if (snapItemChanged(oi, merged)) {
                  state.itemsById.set(merged.id, merged);
                  const pos = idxById.get(merged.id);
                  if (pos !== undefined) state.items[pos] = merged;
                  createOrUpdateItemDom(merged);
                }
              }
              if (typeof isSessionOpenPinBottomActive === 'function' && isSessionOpenPinBottomActive()) scrollToBottom(true);
            } else {
              if (!sameSession && prevSid && typeof cacheCurrentSessionView === 'function') {
                const curSidAfter = state.currentSessionId;
                const curProfAfter = state.currentProfile;
                state.currentSessionId = prevSid;
                state.currentProfile = prevProfile;
                cacheCurrentSessionView();
                state.currentSessionId = curSidAfter;
                state.currentProfile = curProfAfter;
              }
              state.totalItems = nextTotal;
              state.itemsOffset = nextOffset;
              state.hasMoreItems = nextHasMore;
              state.loadingOlderItems = false;
              renderAllItems(nextItems);
            }
          }
          state.pendingPermissions.clear();
          (snap.pending_permissions || []).forEach((p) => state.pendingPermissions.set(p.key, p));
          renderPermissions();
          state.queuedPrompts = Array.isArray(snap.queued_prompts) ? snap.queued_prompts : [];
          renderQueueBar();
          if (typeof VibeTelemetry !== 'undefined') {
            const snapMs = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - snapStarted;
            VibeTelemetry.recordSpan(
              'ws_snapshot',
              snapMs,
              { items: nextItems.length, total: nextTotal, unchanged, same_session: Boolean(sameSession) },
              { cat: 'perf', warnMs: 80, slowEvent: 'slow_render' }
            );
          }
          loadSidebarSessions(state.sessionsLoaded === false && isSidebarSessionsVisible());
          if (pushState.pendingDeepLinkSid || pushState.pendingDeepLinkProfile) {
            const targetSid = pushState.pendingDeepLinkSid;
            const targetProfile = pushState.pendingDeepLinkProfile;
            pushState.pendingDeepLinkSid = '';
            pushState.pendingDeepLinkProfile = '';
            try { history.replaceState(null, '', '/'); } catch (_) {}
            handleOpenSessionDeepLink(targetSid, targetProfile);
          }
        } else if (msg.type === 'queue_update') {
          state.queuedPrompts = Array.isArray(msg.data) ? msg.data : [];
          renderQueueBar();
        } else if (msg.type === 'status') {
          applyStatus(msg.data);
        } else if (msg.type === 'sessions_changed') {
          loadSidebarSessions(state.sessionsLoaded === false && isSidebarSessionsVisible());
        } else if (msg.type === 'usage') {
          applyUsage(msg.data);
        } else if (msg.type === 'item_upsert') {
          if (state.switchingToSessionId) return;
          const it = msg.data;
          const existed = state.itemsById.has(it.id);
          state.itemsById.set(it.id, it);
          if (!existed) {
            state.items.push(it);
            state.totalItems += 1;
          }
          createOrUpdateItemDom(it);
        } else if (msg.type === 'text_delta') {
          if (state.switchingToSessionId) return;
          const { item_id, delta } = msg.data;
          let it = state.itemsById.get(item_id);
          if (!it) {
            it = { id: item_id, type: 'assistant', text: delta };
            state.itemsById.set(item_id, it);
            state.items.push(it);
            state.totalItems += 1;
          } else {
            it.text = (it.text || '') + delta;
          }
          createOrUpdateItemDom(it);
        } else if (msg.type === 'thought_delta') {
          if (state.switchingToSessionId) return;
          const { item_id, delta } = msg.data;
          let it = state.itemsById.get(item_id);
          if (!it) {
            it = { id: item_id, type: 'thought', text: delta };
            state.itemsById.set(item_id, it);
            state.items.push(it);
            state.totalItems += 1;
          } else {
            it.text = (it.text || '') + delta;
          }
          createOrUpdateItemDom(it);
        } else if (msg.type === 'permission_request') {
          state.pendingPermissions.set(msg.data.key, msg.data);
          renderPermissions();
          scrollToBottom(true);
        } else if (msg.type === 'permission_resolved') {
          state.pendingPermissions.delete(msg.data.key);
          renderPermissions();
        } else if (msg.type === 'turn_end') {
          if (typeof finishStreamingMarkdownRenders === 'function') finishStreamingMarkdownRenders();
          else if (typeof flushStreamingMarkdownRenders === 'function') flushStreamingMarkdownRenders({ highlight: true });
          collapseCompletedProcessGroups();
          const sr = String(msg.data?.stopReason || '').toLowerCase();
          if (msg.data?.early_stop_message) {
            showToast(msg.data.early_stop_message, true);
          } else if (sr === 'cancelled') {
            showToast('已中断当前任务');
          }
        } else if (msg.type === 'btw_delta') {
          updateBtwCardDelta(msg.data?.btw_id, msg.data?.delta || '');
        } else if (msg.type === 'btw_done') {
          finishBtwCard(msg.data?.btw_id, msg.data?.text || '', msg.data?.error || '');
        } else if (msg.type === 'toast') {
          if (msg.data?.level === 'error') state.switchingToSessionId = '';
          showToast(msg.data?.message || '', msg.data?.level === 'error');
        }
      };

      ws.onerror = () => {
        // onclose will follow and trigger backoff reconnect
      };

      ws.onclose = (ev) => {
        if (state.ws !== ws) return;
        state.switchingToSessionId = '';
        clearWsTimers();
        state.ws = null;
        els.connDot.className = 'w-2 h-2 rounded-full bg-rose-500 shrink-0';
        const reason = String(ev.reason || '').slice(0, 64);
        const hidden = typeof document !== 'undefined' && document.visibilityState === 'hidden';
        const canRetry = !state.manualClose && ev.code !== 4401 && !hidden;
        if (state.wsOpenedAt && Date.now() - state.wsOpenedAt >= WS_STABLE_MS) state.reconnectDelay = WS_RECONNECT_BASE;
        state.wsOpenedAt = 0;
        const baseDelay = Math.max(WS_RECONNECT_BASE, Number(state.reconnectDelay) || WS_RECONNECT_BASE);
        const factor = reason === 'relay_closed' || reason === 'relay_open_failed' || reason === 'host_offline' ? 2 : 1.5;
        const delay = canRetry ? Math.min(WS_RECONNECT_MAX, Math.round(baseDelay * (0.75 + Math.random() * 0.5))) : 0;
        if (typeof VibeTelemetry !== 'undefined') {
          VibeTelemetry.track(
            'ws_close',
            { code: ev.code, reason, delay, ...(hidden ? { paused: 'hidden' } : {}) },
            { cat: 'ws', level: state.manualClose ? 'info' : 'warn' }
          );
        }
        if (state.manualClose) return;
        if (ev.code === 4401) { showAuthOverlay(); return; }
        clearTimeout(state.reconnectTimer);
        state.reconnectTimer = null;
        if (hidden) return;
        state.reconnectDelay = Math.min(WS_RECONNECT_MAX, Math.round(baseDelay * factor));
        state.reconnectTimer = setTimeout(() => { state.reconnectTimer = null; connectWs(); }, delay);
      };
    }

    // Wake / foreground / network-switch recovery (handles iOS PWA suspension & half-open sockets)
    let _lastSnapshotSyncAt = 0;
    function requestSnapshotSync(force = false) {
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
      const now = Date.now();
      if (!force && now - _lastSnapshotSyncAt < 800) return;
      _lastSnapshotSyncAt = now;
      try {
        state.ws.send(JSON.stringify({ type: 'request_snapshot' }));
      } catch (_) {}
    }

    function reportClientVisibility() {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        try {
          state.ws.send(JSON.stringify({ type: 'client_visibility', visible: document.visibilityState === 'visible' }));
        } catch (_) {}
      }
    }

    document.addEventListener('visibilitychange', () => {
      reportClientVisibility();
      if (document.visibilityState === 'hidden') {
        if (state.reconnectTimer) { clearTimeout(state.reconnectTimer); state.reconnectTimer = null; }
        return;
      }
      if (document.visibilityState === 'visible') {
        if (!state.booted && els.offlineOverlay && !els.offlineOverlay.classList.contains('hidden')) {
          checkAuthAndBoot();
          return;
        }
        ensureWsAlive(true);
        requestSnapshotSync(false);
        if (!isAuthRequired()) loadSidebarSessions(false, { onlyIfStale: true });
      }
    });

    window.addEventListener('pageshow', (ev) => {
      reportClientVisibility();
      if (ev.persisted || document.visibilityState === 'visible') {
        if (!state.booted && els.offlineOverlay && !els.offlineOverlay.classList.contains('hidden')) {
          checkAuthAndBoot();
          return;
        }
        ensureWsAlive(true);
        requestSnapshotSync(false);
      }
    });

    window.addEventListener('online', () => {
      if (!state.booted && els.offlineOverlay && !els.offlineOverlay.classList.contains('hidden')) {
        checkAuthAndBoot();
        return;
      }
      ensureWsAlive(true);
      requestSnapshotSync(false);
    });

    window.addEventListener('offline', () => {
      els.connDot.className = 'w-2 h-2 rounded-full bg-rose-500 shrink-0';
    });

    window.addEventListener('focus', () => {
      reportClientVisibility();
      ensureWsAlive(false);
      requestSnapshotSync(false);
    });

