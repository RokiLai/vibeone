    // =========================================================================
    // Unified Frontend Transport Abstraction (Direct HTTP/WS + Pluggable Relay)
    // =========================================================================
    const createTransportWebSocket = url => new WebSocket(url);

    const VibeTransport = (() => {
      const STORAGE_KEY = 'vibeone_transport_v1';
      const IDB_NAME = 'vibeone_kv_v1';
      const IDB_STORE = 'kv';
      const IDB_TIMEOUT_MS = 1500;
      const DEFAULT_CONFIG = Object.freeze({
        mode: 'direct',
        baseUrl: '',
        relayUrl: '',
        deviceId: '',
        token: '',
      });

      const drivers = new Map();
      let idbPromise = null;

      function openKvDb() {
        if (idbPromise) return idbPromise;
        if (typeof indexedDB === 'undefined') return Promise.resolve(null);
        idbPromise = new Promise((resolve) => {
          let settled = false;
          let timer = null;
          const finish = (db) => {
            if (settled) return;
            settled = true;
            if (timer) { clearTimeout(timer); timer = null; }
            if (!db) idbPromise = null;
            resolve(db || null);
          };
          timer = setTimeout(() => finish(null), IDB_TIMEOUT_MS);
          try {
            const req = indexedDB.open(IDB_NAME, 1);
            req.onupgradeneeded = () => {
              const db = req.result;
              if (!db.objectStoreNames.contains(IDB_STORE)) db.createObjectStore(IDB_STORE);
            };
            req.onsuccess = () => finish(req.result);
            req.onerror = () => finish(null);
            req.onblocked = () => finish(null);
          } catch (_) {
            finish(null);
          }
        });
        return idbPromise;
      }

      async function idbGet(key) {
        const db = await openKvDb();
        if (!db) return null;
        return new Promise((resolve) => {
          let settled = false;
          let timer = null;
          const finish = (val) => {
            if (settled) return;
            settled = true;
            if (timer) { clearTimeout(timer); timer = null; }
            resolve(val ?? null);
          };
          timer = setTimeout(() => finish(null), IDB_TIMEOUT_MS);
          try {
            const tx = db.transaction(IDB_STORE, 'readonly');
            const req = tx.objectStore(IDB_STORE).get(key);
            req.onsuccess = () => finish(req.result);
            req.onerror = () => finish(null);
            tx.onabort = () => finish(null);
          } catch (_) {
            finish(null);
          }
        });
      }

      async function idbPut(key, val) {
        const db = await openKvDb();
        if (!db) return;
        try {
          if (typeof navigator !== 'undefined' && navigator.storage && navigator.storage.persist) {
            navigator.storage.persist().catch(() => {});
          }
        } catch (_) {}
        return new Promise((resolve) => {
          try {
            const tx = db.transaction(IDB_STORE, 'readwrite');
            tx.objectStore(IDB_STORE).put(val, key);
            tx.oncomplete = () => resolve();
            tx.onerror = () => resolve();
          } catch (_) {
            resolve();
          }
        });
      }

      async function idbDelete(key) {
        const db = await openKvDb();
        if (!db) return;
        return new Promise((resolve) => {
          try {
            const tx = db.transaction(IDB_STORE, 'readwrite');
            tx.objectStore(IDB_STORE).delete(key);
            tx.oncomplete = () => resolve();
            tx.onerror = () => resolve();
          } catch (_) {
            resolve();
          }
        });
      }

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
        if (typeof document !== 'undefined' && document.body?.dataset?.vibeoneRelay !== '1') {
          return { ...DEFAULT_CONFIG };
        }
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
        idbPut(STORAGE_KEY, config).catch(() => {});
        return getConfig();
      }

      function resetConfig() {
        if (typeof window !== 'undefined' && window.VibeAccountWorkspace?.credential) return getConfig();
        config = { ...DEFAULT_CONFIG };
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            window.localStorage.removeItem(STORAGE_KEY);
          }
        } catch (_) {}
        idbDelete(STORAGE_KEY).catch(() => {});
        return getConfig();
      }

      async function restoreConfigFromBackup() {
        if (config.mode === 'relay' && config.deviceId) return getConfig();
        const saved = await idbGet(STORAGE_KEY);
        if (saved && saved.mode === 'relay' && saved.deviceId) {
          config = sanitizeConfig(saved);
          try {
            if (typeof window !== 'undefined' && window.localStorage) {
              window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
            }
          } catch (_) {}
        }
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
        return createTransportWebSocket(url);
      }

      function apiFetch(path, init = {}) {
        if (typeof VibeRelayMuse !== 'undefined' && VibeRelayMuse.shouldHandleFetch(path)) {
          return VibeRelayMuse.fetch(path, init);
        }
        const driver = getActiveDriver();
        if (driver && typeof driver.fetch === 'function') {
          return driver.fetch(path, init, getConfig());
        }
        return directFetch(path, init);
      }

      function openSocket(pathOrQuery) {
        if (typeof VibeRelayMuse !== 'undefined' && VibeRelayMuse.shouldHandleSocket(pathOrQuery)) {
          return VibeRelayMuse.openSocket(pathOrQuery);
        }
        const driver = getActiveDriver();
        if (driver && typeof driver.openSocket === 'function') {
          return driver.openSocket(pathOrQuery, getConfig());
        }
        return directOpenSocket(pathOrQuery);
      }

      function resolveAssetUrl(path) {
        if (typeof VibeRelayMuse !== 'undefined') {
          const museUrl = VibeRelayMuse.resolveAssetUrl(path);
          if (museUrl) return museUrl;
        }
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

      const textEncoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;

      function utf8Encode(str) {
        if (textEncoder) return textEncoder.encode(String(str ?? ''));
        const s = unescape(encodeURIComponent(String(str ?? '')));
        const out = new Uint8Array(s.length);
        for (let i = 0; i < s.length; i += 1) out[i] = s.charCodeAt(i);
        return out;
      }

      function escapeMultipartParam(value) {
        return String(value ?? '')
          .replace(/\r/g, '%0D')
          .replace(/\n/g, '%0A')
          .replace(/"/g, '%22');
      }

      function concatUint8Arrays(chunks) {
        let total = 0;
        for (let i = 0; i < chunks.length; i += 1) total += chunks[i].length;
        const merged = new Uint8Array(total);
        let offset = 0;
        for (let i = 0; i < chunks.length; i += 1) {
          merged.set(chunks[i], offset);
          offset += chunks[i].length;
        }
        return merged;
      }

      function isFormDataBody(body) {
        if (!body || typeof body !== 'object') return false;
        if (typeof FormData !== 'undefined' && body instanceof FormData) return true;
        return typeof body.entries === 'function' && Object.prototype.toString.call(body) === '[object FormData]';
      }

      function isBinaryBlobLike(value) {
        if (!value || typeof value !== 'object') return false;
        if (typeof Blob !== 'undefined' && value instanceof Blob) return true;
        return typeof value.arrayBuffer === 'function';
      }

      async function encodeFormData(formData) {
        const boundary = `----VibeOneFormBoundary${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;
        const chunks = [];
        for (const [rawName, value] of formData.entries()) {
          const fieldName = escapeMultipartParam(rawName);
          if (isBinaryBlobLike(value)) {
            const filename = escapeMultipartParam(value.name || 'blob');
            const mime = String(value.type || 'application/octet-stream').replace(/[\r\n]+/g, '');
            chunks.push(
              utf8Encode(
                `--${boundary}\r\nContent-Disposition: form-data; name="${fieldName}"; filename="${filename}"\r\nContent-Type: ${mime}\r\n\r\n`
              )
            );
            chunks.push(new Uint8Array(await value.arrayBuffer()));
            chunks.push(utf8Encode('\r\n'));
          } else {
            chunks.push(
              utf8Encode(`--${boundary}\r\nContent-Disposition: form-data; name="${fieldName}"\r\n\r\n`)
            );
            chunks.push(utf8Encode(String(value ?? '')));
            chunks.push(utf8Encode('\r\n'));
          }
        }
        chunks.push(utf8Encode(`--${boundary}--\r\n`));
        return {
          bytes: concatUint8Arrays(chunks),
          contentType: `multipart/form-data; boundary=${boundary}`,
        };
      }

      async function encodeRequestBody(body) {
        if (body == null) return { bytes: new Uint8Array(0), contentType: null };
        if (typeof body === 'string') return { bytes: utf8Encode(body), contentType: null };
        if (body instanceof Uint8Array) return { bytes: body, contentType: null };
        if (body instanceof ArrayBuffer) return { bytes: new Uint8Array(body), contentType: null };
        if (ArrayBuffer.isView(body)) {
          return { bytes: new Uint8Array(body.buffer, body.byteOffset, body.byteLength), contentType: null };
        }
        if (typeof URLSearchParams !== 'undefined' && body instanceof URLSearchParams) {
          return {
            bytes: utf8Encode(body.toString()),
            contentType: 'application/x-www-form-urlencoded;charset=UTF-8',
          };
        }
        if (isFormDataBody(body)) {
          return encodeFormData(body);
        }
        if (isBinaryBlobLike(body)) {
          return {
            bytes: new Uint8Array(await body.arrayBuffer()),
            contentType: body.type ? String(body.type) : null,
          };
        }
        return { bytes: utf8Encode(String(body)), contentType: null };
      }

      return {
        getMode,
        getConfig,
        useAccountMuse() {
          config = { ...DEFAULT_CONFIG, mode: 'relay', relayUrl: location.origin };
        },
        useAccountHost(deviceId) {
          config = deviceId ? { ...DEFAULT_CONFIG, mode: 'relay', relayUrl: location.origin, deviceId } : loadConfig();
        },
        setConfig,
        resetConfig,
        restoreConfigFromBackup,
        idbGet,
        idbPut,
        idbDelete,
        registerDriver,
        resolveHttpUrl,
        resolveWsUrl,
        resolveAssetUrl,
        fetchAssetBlobUrl,
        encodeRequestBody,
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
