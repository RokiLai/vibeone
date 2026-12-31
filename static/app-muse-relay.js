    // =========================================================================
    // Cloud-Hosted Relay Muse Transport Driver (Direct to Relay, No Host Needed)
    // =========================================================================
    const VibeRelayMuse = (() => {
      const TOKEN_KEY = 'vibeone_relay_muse_tok_v1';
      let accountPath = '';
      const accountPage = () => typeof document !== 'undefined' && document.body?.dataset.vibeoneRelay === '1';
      const unavailable = () => ({authenticated: false, enabled: false});

      async function accountStatus() {
        if (!accountPage()) return unavailable();
        const res = await window.fetch('/relay/muse/account/status', {credentials: 'same-origin', cache: 'no-store'});
        if (!res.ok) throw Object.assign(new Error('Muse status unavailable'), {code: res.status === 401 ? 'unauthorized' : 'unavailable'});
        const data = await res.json();
        if (!data.authenticated || !/^[a-f0-9]{64}$/.test(data.context)) throw new Error('Invalid account status');
        const next = '/relay/muse/account/' + data.context;
        if (accountPath && accountPath !== next) throw new Error('Account session changed');
        accountPath = next;
        return data;
      }

      async function changeSettings(action) {
        if (!accountPage() || !accountPath || !['key/rotate', 'disable'].includes(action)) {
          throw new Error('Account session required');
        }
        const res = await window.fetch(accountPath + '/' + action, {
          method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
          headers: {'Content-Type':'application/json'}, body: '{}',
        });
        if (!res.ok) throw new Error('Account operation failed');
        return res.json();
      }

      function useAccount(status) {
        accountPath = '/relay/muse/account/' + status.context;
        VibeTransport.useAccountMuse();
      }

      let statusPromise = null;

      function getRelayBase() {
        if (accountPage()) return location.origin;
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
        if (typeof document !== 'undefined') return '';
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            return String(window.localStorage.getItem(TOKEN_KEY) || '').trim();
          }
        } catch (_) {}
        return '';
      }

      function saveToken(tok) {
        if (typeof document !== 'undefined') return;
        const clean = String(tok || '').trim();
        if (!clean) return;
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
        if (typeof document !== 'undefined') return accountPage();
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
        if (accountPage()) return Boolean(accountPath) && (window.VibeAccountWorkspace?.cloud || isMuseProfileSelected());
        return isRelayMode() && isMuseProfileSelected() && Boolean(loadToken());
      }

      async function checkStatus() {
        if (!accountPage()) return unavailable();
        if (!statusPromise) statusPromise = accountStatus().finally(() => { statusPromise = null; });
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

      function hasHostConnection() {
        return !window.VibeAccountWorkspace?.cloud && Boolean(window.VibeAccountWorkspace?.credential);
      }

      function shouldHandleFetch(rawPath) {
        if (accountPage()) {
          if (!isActive()) return false;
          // A bound or paired computer still supplies the other development profiles.
          if (hasHostConnection() && rawPath.split('?')[0] === '/api/profiles') return false;
          return true;
        }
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
        if (accountPath) {
          if (String(rawPath).split('?')[0] === '/api/profiles') {
            return Response.json({profiles: [], current_profile: 'muse'});
          }
          if (!mapped || !/^\/relay\/muse\/(sessions|upload|uploads)(?:[/?]|$)/.test(mapped)) {
            return new Response('{}', {status: 404});
          }
          const url = new URL(mapped.replace('/relay/muse', accountPath), location.origin);
          if (!url.pathname.startsWith(accountPath + '/')) throw new Error('Invalid Muse path');
          const headers = new Headers(init.headers);
          headers.delete('Authorization');
          return window.fetch(url, {...init, headers, credentials: 'same-origin', cache: 'no-store'});
        }
        const tok = loadToken();
        const headers = new Headers((init && init.headers) || undefined);
        if (tok && !headers.has('Authorization')) {
          headers.set('Authorization', `Bearer ${tok}`);
        }
        return window.fetch(`${getRelayBase()}${mapped}`, { ...(init || {}), headers });
      }

      function shouldHandleSocket(pathOrQuery) {
        if (accountPage()) return isActive();
        if (!isRelayMode() || !loadToken()) return false;
        const raw = String(pathOrQuery || '');
        if (raw.includes('profile=muse')) return true;
        return isMuseProfileSelected();
      }

      function openSocket(pathOrQuery) {
        const tok = loadToken();
        const q = new URLSearchParams();
        if (!accountPath) q.set('token', tok);
        const raw = String(pathOrQuery || '');
        const idx = raw.indexOf('?');
        if (idx >= 0) {
          const orig = new URLSearchParams(raw.slice(idx + 1));
          const sid = orig.get('session') || orig.get('session_id');
          if (sid) q.set('session_id', sid);
        }
        if (accountPath) {
          const socket = createTransportWebSocket(`${getRelayWsBase()}${accountPath}/ws?${q}`);
          socket.addEventListener('close', event => {
            if (state.ws === socket && event.code === 4401) window.VibeAccountWorkspace.leave();
          });
          return socket;
        }
        return createTransportWebSocket(`${getRelayWsBase()}/relay/muse/ws?${q.toString()}`);
      }

      function resolveAssetUrl(path) {
        const s = String(path || '');
        if (!s.startsWith('/relay/muse/uploads/')) return null;
        const tok = loadToken();
        if (!isRelayMode()) return null;
        if (accountPath) return location.origin + s.split('?')[0].replace('/relay/muse', accountPath);
        const sep = s.includes('?') ? '&' : '?';
        return `${getRelayBase()}${s}${tok ? `${sep}token=${encodeURIComponent(tok)}` : ''}`;
      }

      return {
        accountStatus, useAccount, getRelayBase,
        loadToken,
        saveToken,
        restoreTokenFromIdb,
        isRelayMode,
        isActive,
        changeSettings,
        checkStatus,
        shouldHandleFetch,
        fetch: fetchMuse,
        shouldHandleSocket,
        openSocket,
        resolveAssetUrl,
      };
    })();
