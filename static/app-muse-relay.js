    // =========================================================================
    // Cloud-Hosted Relay Muse Transport Driver (Direct to Relay, No Host Needed)
    // =========================================================================
    const VibeRelayMuse = (() => {
      const TOKEN_KEY = 'vibeone_relay_muse_tok_v1';
      let cachedEnabled = null;
      let statusPromise = null;
      let mintPromise = null;

      function getRelayBase() {
        if (typeof VibeTransport !== 'undefined') {
          const cfg = VibeTransport.getConfig();
          if (cfg && cfg.relayUrl) return cfg.relayUrl.replace(/\/+$/, '');
        }
        return typeof location !== 'undefined' ? location.origin : '';
      }

      function getRelayWsBase() {
        const http = getRelayBase();
        if (http.startsWith('https://')) return 'wss://' + http.slice(8);
        if (http.startsWith('http://')) return 'ws://' + http.slice(7);
        return http;
      }

      function loadToken() {
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            return String(window.localStorage.getItem(TOKEN_KEY) || '').trim();
          }
        } catch (_) {}
        return '';
      }

      function saveToken(tok) {
        const clean = String(tok || '').trim();
        if (!clean) return;
        cachedEnabled = null;
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            window.localStorage.setItem(TOKEN_KEY, clean);
          }
        } catch (_) {}
        if (typeof VibeTransport !== 'undefined' && VibeTransport.idbPut) {
          VibeTransport.idbPut(TOKEN_KEY, clean).catch(() => {});
        }
      }

      async function restoreTokenFromIdb() {
        const cur = loadToken();
        if (cur) return cur;
        if (typeof VibeTransport !== 'undefined' && VibeTransport.idbGet) {
          const saved = await VibeTransport.idbGet(TOKEN_KEY).catch(() => null);
          if (saved && typeof saved === 'string') {
            saveToken(saved);
            return saved;
          }
        }
        return '';
      }

      function isRelayMode() {
        return typeof VibeTransport !== 'undefined' && VibeTransport.getMode() === 'relay';
      }

      function isMuseProfileSelected() {
        if (typeof state !== 'undefined' && state.currentProfile) {
          return state.currentProfile === 'muse';
        }
        if (typeof readSavedView === 'function') {
          return readSavedView().profile === 'muse';
        }
        return false;
      }

      function isActive() {
        return isRelayMode() && isMuseProfileSelected() && Boolean(loadToken());
      }

      async function ensureTokenViaHost() {
        const existing = await restoreTokenFromIdb();
        if (existing) return existing;
        if (!isRelayMode()) return '';
        if (mintPromise) return mintPromise;
        mintPromise = (async () => {
          try {
            const res = await VibeTransport.apiFetch('/api/relay/muse-token', {
              method: 'POST',
              credentials: 'same-origin',
            });
            if (!res || !res.ok) return '';
            const data = await res.json().catch(() => ({}));
            if (data && data.ok && data.token) {
              saveToken(data.token);
              cachedEnabled = true;
              if (isMuseProfileSelected() && typeof forceReconnectWs === 'function') {
                forceReconnectWs('muse_cloud_ready');
                if (typeof loadSidebarSessions === 'function') loadSidebarSessions(true);
              }
              return data.token;
            }
          } catch (_) {}
          return '';
        })().finally(() => {
          mintPromise = null;
        });
        return mintPromise;
      }

      async function checkStatus(force = false) {
        if (!isRelayMode()) return { authenticated: false, enabled: false };
        if (!force && cachedEnabled === true && loadToken()) {
          return { authenticated: true, enabled: true };
        }
        if (statusPromise) return statusPromise;
        statusPromise = (async () => {
          let tok = await restoreTokenFromIdb();
          if (!tok) tok = await ensureTokenViaHost();
          if (!tok) return { authenticated: false, enabled: false };
          try {
            const res = await window.fetch(`${getRelayBase()}/relay/muse/status`, {
              headers: { Authorization: `Bearer ${tok}` },
            });
            if (!res.ok) return { authenticated: false, enabled: false };
            const data = await res.json().catch(() => ({}));
            if (data && data.enabled) cachedEnabled = true;
            return data || { authenticated: false, enabled: false };
          } catch (_) {
            return { authenticated: false, enabled: false };
          }
        })().finally(() => {
          statusPromise = null;
        });
        return statusPromise;
      }

      function mapHttpPath(rawPath) {
        const s = String(rawPath || '');
        if (!isActive()) return null;
        if (s.startsWith('/relay/muse/')) return s;
        if (s.startsWith('/api/sessions')) {
          return '/relay/muse' + s.slice('/api'.length);
        }
        if (s === '/api/upload' || s.startsWith('/api/upload?')) {
          return '/relay/muse/upload' + s.slice('/api/upload'.length);
        }
        if (s.startsWith('/api/quota')) {
          return '__MUSE_EMPTY_QUOTA__';
        }
        if (s === '/api/auth/status' || s.startsWith('/api/auth/status?')) {
          return '__MUSE_AUTH_OK__';
        }
        return null;
      }

      function shouldHandleFetch(rawPath) {
        return mapHttpPath(rawPath) !== null;
      }

      async function fetchMuse(rawPath, init = {}) {
        const mapped = mapHttpPath(rawPath);
        if (mapped === '__MUSE_EMPTY_QUOTA__') {
          return new Response(
            JSON.stringify({ profile: 'muse', endpoint: 'muse-cloud', summary: [], groups: [], accounts: [], cached: false }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }
          );
        }
        if (mapped === '__MUSE_AUTH_OK__') {
          return new Response(
            JSON.stringify({ authenticated: true, passkey_enabled: true }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }
          );
        }
        const tok = loadToken();
        const headers = new Headers((init && init.headers) || undefined);
        if (tok && !headers.has('Authorization')) {
          headers.set('Authorization', `Bearer ${tok}`);
        }
        return window.fetch(`${getRelayBase()}${mapped}`, { ...(init || {}), headers });
      }

      function shouldHandleSocket(pathOrQuery) {
        if (!isRelayMode() || !loadToken()) return false;
        const raw = String(pathOrQuery || '');
        if (raw.includes('profile=muse')) return true;
        return isMuseProfileSelected();
      }

      function openSocket(pathOrQuery) {
        const tok = loadToken();
        const q = new URLSearchParams();
        q.set('token', tok);
        const raw = String(pathOrQuery || '');
        const idx = raw.indexOf('?');
        if (idx >= 0) {
          const orig = new URLSearchParams(raw.slice(idx + 1));
          const sid = orig.get('session') || orig.get('session_id');
          if (sid) q.set('session_id', sid);
        }
        return createTransportWebSocket(`${getRelayWsBase()}/relay/muse/ws?${q.toString()}`);
      }

      function resolveAssetUrl(path) {
        const s = String(path || '');
        if (!s.startsWith('/relay/muse/uploads/')) return null;
        const tok = loadToken();
        const sep = s.includes('?') ? '&' : '?';
        return `${getRelayBase()}${s}${tok ? `${sep}token=${encodeURIComponent(tok)}` : ''}`;
      }

      function handlePasskeyLoginResult(data, relayBase) {
        if (data && data.relay_session_token) saveToken(data.relay_session_token);
        if (!data || !data.muse_only) return false;
        VibeTransport.setConfig({ mode: 'relay', relayUrl: relayBase, deviceId: data.device_id || '' });
        if (typeof state !== 'undefined') state.currentProfile = 'muse';
        if (typeof persistCurrentView === 'function') persistCurrentView();
        if (typeof VibeRelayUi !== 'undefined') VibeRelayUi.renderModeBadge();
        if (typeof checkAuthAndBoot === 'function') checkAuthAndBoot();
        return true;
      }

      function setCachedEnabled(val) {
        cachedEnabled = Boolean(val);
      }

      return {
        getRelayBase,
        loadToken,
        saveToken,
        setCachedEnabled,
        restoreTokenFromIdb,
        isRelayMode,
        isActive,
        ensureTokenViaHost,
        checkStatus,
        handlePasskeyLoginResult,
        shouldHandleFetch,
        fetch: fetchMuse,
        shouldHandleSocket,
        openSocket,
        resolveAssetUrl,
      };
    })();
