    // =========================================================================
    // Unified Frontend Transport Abstraction (Direct HTTP/WS + Pluggable Relay)
    // =========================================================================
    const VibeTransport = (() => {
      const STORAGE_KEY = 'vibeone_transport_v1';
      const DEFAULT_CONFIG = Object.freeze({
        mode: 'direct',
        baseUrl: '',
        relayUrl: '',
        deviceId: '',
        token: '',
      });

      const drivers = new Map();

      function normalizeBaseUrl(raw) {
        const s = String(raw || '').trim();
        if (!s) return '';
        return s.replace(/\/+$/, '');
      }

      function sanitizeConfig(raw) {
        const src = raw && typeof raw === 'object' ? raw : {};
        const mode = String(src.mode || 'direct').trim().toLowerCase() || 'direct';
        return {
          mode,
          baseUrl: normalizeBaseUrl(src.baseUrl),
          relayUrl: normalizeBaseUrl(src.relayUrl),
          deviceId: String(src.deviceId || '').trim(),
          token: String(src.token || '').trim(),
        };
      }

      function loadConfig() {
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            const raw = window.localStorage.getItem(STORAGE_KEY);
            if (raw) return sanitizeConfig(JSON.parse(raw));
          }
        } catch (_) {}
        return { ...DEFAULT_CONFIG };
      }

      let config = loadConfig();

      function getConfig() {
        return { ...config };
      }

      function getMode() {
        return config.mode || 'direct';
      }

      function setConfig(partial) {
        config = sanitizeConfig({ ...config, ...(partial || {}) });
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
          }
        } catch (_) {}
        return getConfig();
      }

      function resetConfig() {
        config = { ...DEFAULT_CONFIG };
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            window.localStorage.removeItem(STORAGE_KEY);
          }
        } catch (_) {}
        return getConfig();
      }

      function registerDriver(mode, driver) {
        const key = String(mode || '').trim().toLowerCase();
        if (!key || !driver || typeof driver !== 'object') return;
        drivers.set(key, driver);
      }

      function getActiveDriver() {
        return drivers.get(getMode()) || null;
      }

      function isAbsoluteUrl(url) {
        return /^(?:https?:|wss?:|data:|blob:)/i.test(String(url || ''));
      }

      function resolveHttpUrl(path) {
        const p = String(path || '');
        if (!p || isAbsoluteUrl(p)) return p;
        const normalized = p.startsWith('/') ? p : `/${p}`;
        return config.baseUrl ? `${config.baseUrl}${normalized}` : normalized;
      }

      function resolveWsUrl(pathOrQuery) {
        const raw = String(pathOrQuery || '/ws');
        if (/^wss?:/i.test(raw)) return raw;
        const normalized = raw.startsWith('/') ? raw : `/ws${raw.startsWith('?') ? raw : `?${raw}`}`;
        if (config.baseUrl) {
          const m = config.baseUrl.match(/^(https?):\/\/([^/?#]+)/i);
          if (m) {
            const proto = m[1].toLowerCase() === 'https' ? 'wss:' : 'ws:';
            return `${proto}//${m[2]}${normalized}`;
          }
        }
        const proto = typeof location !== 'undefined' && location.protocol === 'https:' ? 'wss:' : 'ws:';
        const host = typeof location !== 'undefined' && location.host ? location.host : 'localhost';
        return `${proto}//${host}${normalized}`;
      }

      function directFetch(path, init = {}) {
        const url = resolveHttpUrl(path);
        const nextInit = init ? { ...init } : {};
        if (!nextInit.credentials && !config.baseUrl) {
          nextInit.credentials = 'same-origin';
        }
        if (config.baseUrl && config.token) {
          try {
            const headers = new Headers(nextInit.headers || undefined);
            if (!headers.has('Authorization')) {
              headers.set('Authorization', `Bearer ${config.token}`);
            }
            nextInit.headers = headers;
          } catch (_) {}
        }
        const fetchImpl = typeof window !== 'undefined' && typeof window.fetch === 'function'
          ? window.fetch.bind(window)
          : fetch;
        return fetchImpl(url, nextInit);
      }

      function directOpenSocket(pathOrQuery) {
        const url = resolveWsUrl(pathOrQuery);
        return new WebSocket(url);
      }

      function apiFetch(path, init = {}) {
        const driver = getActiveDriver();
        if (driver && typeof driver.fetch === 'function') {
          return driver.fetch(path, init, getConfig());
        }
        return directFetch(path, init);
      }

      function openSocket(pathOrQuery) {
        const driver = getActiveDriver();
        if (driver && typeof driver.openSocket === 'function') {
          return driver.openSocket(pathOrQuery, getConfig());
        }
        return directOpenSocket(pathOrQuery);
      }

      function resolveAssetUrl(path) {
        const driver = getActiveDriver();
        if (driver && typeof driver.resolveAssetUrl === 'function') {
          return driver.resolveAssetUrl(path, getConfig());
        }
        return resolveHttpUrl(path);
      }

      async function fetchAssetBlobUrl(path) {
        const driver = getActiveDriver();
        if (driver && typeof driver.fetchAssetBlobUrl === 'function') {
          return driver.fetchAssetBlobUrl(path, getConfig());
        }
        return resolveHttpUrl(path);
      }

      return {
        getMode,
        getConfig,
        setConfig,
        resetConfig,
        registerDriver,
        resolveHttpUrl,
        resolveWsUrl,
        resolveAssetUrl,
        fetchAssetBlobUrl,
        fetch: apiFetch,
        apiFetch,
        openSocket,
      };
    })();

    if (typeof window !== 'undefined') {
      window.vibeTransport = VibeTransport;
    }

    function apiFetch(path, init) {
      return VibeTransport.apiFetch(path, init);
    }

    function openVibeSocket(pathOrQuery) {
      return VibeTransport.openSocket(pathOrQuery);
    }

    function resolveVibeAssetUrl(path) {
      return VibeTransport.resolveAssetUrl(path);
    }
