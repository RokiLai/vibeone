    // =========================================================================
    // E2EE Relay Transport Driver for VibeTransport
    // =========================================================================
    const VibeRelay = (() => {
      const CRED_STORAGE_KEY = 'vibeone_relay_cred_v1';
      const CONNECT_TIMEOUT_MS = 10000;
      const RPC_TIMEOUT_MS = 30000;
      const CHUNK_BYTES = 48 * 1024;

      let ws = null;
      let wsReadyPromise = null;
      let aesKey = null;
      let seqCounter = 0;
      let rpcCounter = 0;
      let wsStreamCounter = 0;
      let hostOnline = false;

      const pendingRpc = new Map();
      const pendingRpcChunks = new Map();
      const virtualSockets = new Map();
      const blobUrlCache = new Map();

      function randId(prefix) {
        const chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
        let out = '';
        for (let i = 0; i < 10; i += 1) out += chars[Math.floor(Math.random() * chars.length)];
        return `${prefix}_${out}`;
      }

      function loadCredentials() {
        try {
          const raw = typeof window !== 'undefined' && window.localStorage
            ? window.localStorage.getItem(CRED_STORAGE_KEY)
            : null;
          if (raw) return JSON.parse(raw);
        } catch (_) {}
        return null;
      }

      function saveCredentials(cred) {
        try { if (typeof window !== 'undefined' && window.localStorage) window.localStorage.setItem(CRED_STORAGE_KEY, JSON.stringify(cred)); } catch (_) {}
        if (typeof VibeTransport !== 'undefined' && VibeTransport.idbPut) VibeTransport.idbPut(CRED_STORAGE_KEY, cred).catch(() => {});
      }

      function clearCredentials() {
        try { if (typeof window !== 'undefined' && window.localStorage) window.localStorage.removeItem(CRED_STORAGE_KEY); } catch (_) {}
        if (typeof VibeTransport !== 'undefined' && VibeTransport.idbDelete) VibeTransport.idbDelete(CRED_STORAGE_KEY).catch(() => {});
        disconnect();
      }

      async function restoreFromBackup() {
        if (typeof VibeTransport !== 'undefined' && VibeTransport.restoreConfigFromBackup) {
          await VibeTransport.restoreConfigFromBackup();
        }
        if (loadCredentials()) return true;
        const saved = typeof VibeTransport !== 'undefined' && VibeTransport.idbGet
          ? await VibeTransport.idbGet(CRED_STORAGE_KEY)
          : null;
        if (!saved || !saved.deviceId || !saved.hostPubB64 || !saved.privateJwk) return false;
        saveCredentials(saved);
        if (VibeTransport.getMode() !== 'relay') {
          VibeTransport.setConfig({ mode: 'relay', relayUrl: saved.relayUrl || '', deviceId: saved.deviceId });
        }
        return true;
      }

      function normalizeHttpBase(raw) {
        const s = String(raw || '').trim().replace(/\/+$/, '');
        if (!s) return typeof location !== 'undefined' ? location.origin : '';
        if (s.startsWith('wss://')) return 'https://' + s.slice(6);
        if (s.startsWith('ws://')) return 'http://' + s.slice(5);
        return s;
      }

      function normalizeRelayClientWsUrl(raw) {
        const httpBase = normalizeHttpBase(raw);
        const wsBase = httpBase.startsWith('https://')
          ? 'wss://' + httpBase.slice(8)
          : httpBase.startsWith('http://')
            ? 'ws://' + httpBase.slice(7)
            : httpBase;
        return wsBase.endsWith('/relay/client') ? wsBase : `${wsBase}/relay/client`;
      }

      function detectClientLabel() {
        const ua = typeof navigator !== 'undefined' ? (navigator.userAgent || '') : '';
        const os = /iPhone/i.test(ua) ? 'iPhone' : /iPad/i.test(ua) ? 'iPad' : /Android/i.test(ua) ? 'Android' : /Mac/i.test(ua) ? 'Mac' : /Win/i.test(ua) ? 'Windows' : 'Device';
        return `${os} ${/Edg/i.test(ua) ? 'Edge' : /CriOS|Chrome/i.test(ua) ? 'Chrome' : /Firefox/i.test(ua) ? 'Firefox' : /Safari/i.test(ua) ? 'Safari' : 'Web'}`;
      }
      async function pairWithCredentials({ relayUrl, deviceId, hostPubB64, authTicket = '', pairCode = '', keypair = null, clientId = '' }) {
        const base = normalizeHttpBase(relayUrl);
        const kp = keypair || await VibeCrypto.generateKeypair();
        const cred = {
          clientId: clientId || randId('cli'),
          label: detectClientLabel(),
          deviceId: String(deviceId || '').trim(),
          hostPubB64: String(hostPubB64 || '').trim(),
          publicKeyB64: kp.publicKeyB64,
          privateJwk: kp.privateJwk,
          relayUrl: base,
        };
        if (authTicket) cred.pendingAuthTicket = String(authTicket).trim();
        if (pairCode) cred.pendingPairCode = String(pairCode).trim();
        saveCredentials(cred);
        disconnect();
        VibeTransport.setConfig({ mode: 'relay', relayUrl: base, deviceId: cred.deviceId });
        return { deviceId: cred.deviceId, clientId: cred.clientId, relayUrl: base };
      }

      async function pairWithCode(relayUrl, pairCode) {
        const base = normalizeHttpBase(relayUrl);
        const res = await window.fetch(`${base}/relay/pair/lookup`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ pair_code: String(pairCode || '').trim() }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `Pairing failed (HTTP ${res.status})`);
        }
        const info = await res.json();
        return pairWithCredentials({ relayUrl: base, deviceId: info.device_id, hostPubB64: info.host_pub_b64, pairCode });
      }

      function rejectPendingRpcs(err) {
        pendingRpc.forEach((entry) => {
          clearTimeout(entry.timer);
          entry.reject(err);
        });
        pendingRpc.clear();
        pendingRpcChunks.clear();
      }

      function disconnect() {
        wsReadyPromise = null;
        aesKey = null;
        hostOnline = false;
        if (ws) {
          try { ws.close(1000, 'relay_reset'); } catch (_) {}
          ws = null;
        }
        rejectPendingRpcs(new Error('Relay disconnected'));
        virtualSockets.forEach((vs) => vs._emitClose(1006, 'relay_disconnected'));
        virtualSockets.clear();
      }

      async function ensureConnected(cfg) {
        if (ws && ws.readyState === WebSocket.OPEN && aesKey) return;
        if (wsReadyPromise) return wsReadyPromise;

        const cred = loadCredentials();
        if (!cred || !cred.deviceId || !cred.hostPubB64 || !cred.privateJwk) {
          throw new Error('Relay is not paired yet');
        }

        const relayWsUrl = normalizeRelayClientWsUrl((cfg && cfg.relayUrl) || cred.relayUrl);
        wsReadyPromise = new Promise((resolve, reject) => {
          const sock = new WebSocket(relayWsUrl);
          ws = sock;
          let settled = false;
          let decryptQueue = Promise.resolve();
          let connectTimer = null;
          const clearConnectTimer = () => {
            if (connectTimer) { clearTimeout(connectTimer); connectTimer = null; }
          };
          connectTimer = setTimeout(() => {
            if (settled) return;
            settled = true;
            clearConnectTimer();
            if (ws === sock) { ws = null; aesKey = null; wsReadyPromise = null; hostOnline = false; }
            try { sock.close(); } catch (_) {}
            reject(new Error('Relay WebSocket connect timeout'));
          }, CONNECT_TIMEOUT_MS);

          sock.onopen = () => {
            const hello = {
              type: 'client_hello',
              device_id: cred.deviceId,
              client_id: cred.clientId,
              public_key_b64: cred.publicKeyB64,
              label: cred.label || detectClientLabel(),
            };
            if (cred.pendingPairCode) hello.pair_code = cred.pendingPairCode;
            if (cred.pendingAuthTicket) hello.auth_ticket = cred.pendingAuthTicket;
            sock.send(JSON.stringify(hello));
          };

          sock.onmessage = (ev) => {
            let msg;
            try { msg = JSON.parse(ev.data); } catch (_) { return; }
            if (msg.type === 'frame') {
              decryptQueue = decryptQueue.then(async () => {
                if (ws !== sock || !aesKey) return;
                try {
                  const inner = await VibeCrypto.decryptFrame(aesKey, msg);
                  handleDecryptedInner(inner);
                } catch (err) {
                  if (typeof console !== 'undefined') console.warn('Relay frame decrypt failed:', err);
                }
              });
              return;
            }
            if (msg.type === 'client_ready') {
              hostOnline = Boolean(msg.host_online);
              if (hostOnline && msg.paired && (cred.pendingPairCode || cred.pendingAuthTicket)) {
                delete cred.pendingPairCode;
                delete cred.pendingAuthTicket;
                saveCredentials(cred);
              }
              decryptQueue = decryptQueue.then(async () => {
                try {
                  const priv = await VibeCrypto.importPrivateKey(cred.privateJwk);
                  aesKey = await VibeCrypto.deriveSessionKey(
                    priv,
                    cred.publicKeyB64,
                    cred.hostPubB64,
                    cred.deviceId
                  );
                  clearConnectTimer();
                  if (!settled) { settled = true; resolve(); }
                } catch (err) {
                  clearConnectTimer();
                  if (ws === sock) wsReadyPromise = null;
                  if (!settled) { settled = true; reject(err); }
                }
              });
              return;
            }
            if (msg.type === 'host_online') {
              hostOnline = true;
              if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('vibeone:relay_host_online'));
              return;
            }
            if (msg.type === 'client_rejected') {
              const rejErr = Object.assign(new Error('Relay client rejected by host'), { code: 'RELAY_CLIENT_REJECTED' });
              rejectPendingRpcs(rejErr);
              virtualSockets.forEach((vs) => vs._emitClose(4003, 'client_rejected'));
              virtualSockets.clear();
              if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('vibeone:relay_rejected', { detail: msg }));
              return;
            }
            if (msg.type === 'host_offline') {
              hostOnline = false;
              rejectPendingRpcs(new Error('Relay host offline'));
              virtualSockets.forEach((vs) => vs._emitClose(1006, 'host_offline'));
              virtualSockets.clear();
              return;
            }
          };

          sock.onerror = () => {
            clearConnectTimer();
            if (!settled) {
              settled = true;
              wsReadyPromise = null;
              reject(new Error('Relay WebSocket connection error'));
            }
          };

          sock.onclose = () => {
            clearConnectTimer();
            if (ws === sock) { ws = null; aesKey = null; wsReadyPromise = null; hostOnline = false; }
            if (!settled) {
              settled = true;
              reject(new Error('Relay WebSocket closed before ready'));
            }
            rejectPendingRpcs(new Error('Relay disconnected'));
            virtualSockets.forEach((vs) => vs._emitClose(1006, 'relay_closed'));
            virtualSockets.clear();
          };
        });

        return wsReadyPromise;
      }

      async function sendEncryptedInner(inner, cfg) {
        await ensureConnected(cfg);
        const cred = loadCredentials();
        seqCounter += 1;
        const env = await VibeCrypto.encryptFrame(aesKey, inner, {
          deviceId: cred.deviceId,
          clientId: cred.clientId,
          seq: seqCounter,
        });
        ws.send(JSON.stringify(env));
      }

      function makeResponse(resPayload, rawBytes = null) {
        const status = Number(resPayload.status || 200);
        const rawHeaders = resPayload.headers || {};
        const lowerHeaders = {};
        Object.keys(rawHeaders).forEach((k) => {
          lowerHeaders[k.toLowerCase()] = String(rawHeaders[k]);
        });
        const bytes = rawBytes || (resPayload.body_b64 ? VibeCrypto.b64StdDecode(resPayload.body_b64) : new Uint8Array(0));
        return {
          ok: status >= 200 && status < 300,
          status,
          headers: {
            get(name) {
              return lowerHeaders[String(name || '').toLowerCase()] || null;
            },
          },
          async arrayBuffer() {
            return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
          },
          async text() {
            return VibeCrypto.utf8Decode(bytes);
          },
          async json() {
            return JSON.parse(VibeCrypto.utf8Decode(bytes));
          },
          async blob() {
            return new Blob([bytes], { type: lowerHeaders['content-type'] || 'application/octet-stream' });
          },
        };
      }

      function handleDecryptedInner(inner) {
        const ch = inner && inner.ch;
        if (ch === 'rpc_res') {
          const entry = pendingRpc.get(inner.id);
          if (entry) {
            pendingRpc.delete(inner.id);
            clearTimeout(entry.timer);
            entry.resolve(makeResponse(inner));
          }
          return;
        }
        if (ch === 'rpc_res_start') {
          pendingRpcChunks.set(inner.id, {
            status: inner.status,
            headers: inner.headers || {},
            totalChunks: Number(inner.total_chunks || 0),
            chunks: new Map(),
          });
          return;
        }
        if (ch === 'rpc_res_chunk') {
          const acc = pendingRpcChunks.get(inner.id);
          if (acc) acc.chunks.set(Number(inner.idx || 0), VibeCrypto.b64StdDecode(inner.data_b64 || ''));
          return;
        }
        if (ch === 'rpc_res_end') {
          const acc = pendingRpcChunks.get(inner.id);
          pendingRpcChunks.delete(inner.id);
          const entry = pendingRpc.get(inner.id);
          if (acc && entry) {
            pendingRpc.delete(inner.id);
            clearTimeout(entry.timer);
            let totalLen = 0;
            const ordered = [];
            for (let i = 0; i < acc.totalChunks; i += 1) {
              const piece = acc.chunks.get(i) || new Uint8Array(0);
              ordered.push(piece);
              totalLen += piece.length;
            }
            const merged = new Uint8Array(totalLen);
            let offset = 0;
            ordered.forEach((p) => { merged.set(p, offset); offset += p.length; });
            entry.resolve(makeResponse(acc, merged));
          }
          return;
        }
        if (ch === 'ws_opened') {
          const vs = virtualSockets.get(inner.sid);
          if (vs) vs._emitOpen();
        } else if (ch === 'ws_msg') {
          const vs = virtualSockets.get(inner.sid);
          if (vs) vs._emitMessage(inner.data);
        } else if (ch === 'ws_close') {
          const vs = virtualSockets.get(inner.sid);
          if (vs) {
            virtualSockets.delete(inner.sid);
            vs._emitClose(Number(inner.code || 1000), String(inner.reason || ''));
          }
        }
      }

      async function relayFetch(path, init = {}, cfg = null) {
        rpcCounter += 1;
        const id = `r_${rpcCounter}`;
        const method = String((init && init.method) || 'GET').toUpperCase();
        const headers = {};
        if (init && init.headers) {
          if (typeof init.headers.forEach === 'function') {
            init.headers.forEach((v, k) => { headers[k] = v; });
          } else {
            Object.entries(init.headers).forEach(([k, v]) => { headers[k] = String(v); });
          }
        }
        const encoded = await VibeTransport.encodeRequestBody(init && init.body);
        const bodyBytes = encoded.bytes;
        if (encoded.contentType && !Object.keys(headers).some((k) => k.toLowerCase() === 'content-type')) {
          headers['Content-Type'] = encoded.contentType;
        }

        await ensureConnected(cfg);
        if (!hostOnline) throw new Error('Relay host offline');
        let timer = null;
        const resPromise = new Promise((resolve, reject) => {
          timer = setTimeout(() => {
            pendingRpc.delete(id);
            pendingRpcChunks.delete(id);
            reject(new Error(`Relay RPC timeout: ${method} ${path}`));
          }, RPC_TIMEOUT_MS);
          pendingRpc.set(id, { resolve, reject, timer });
        });

        try {
          if (bodyBytes.length <= CHUNK_BYTES) {
            await sendEncryptedInner({
              ch: 'rpc_req', id, method, path: String(path || '/'), headers,
              body_b64: bodyBytes.length ? VibeCrypto.b64StdEncode(bodyBytes) : '',
            }, cfg);
          } else {
            const totalChunks = Math.ceil(bodyBytes.length / CHUNK_BYTES);
            await sendEncryptedInner({
              ch: 'rpc_req_start', id, method, path: String(path || '/'), headers,
              total_bytes: bodyBytes.length, total_chunks: totalChunks,
            }, cfg);
            for (let idx = 0; idx < totalChunks; idx += 1) {
              const slice = bodyBytes.subarray(idx * CHUNK_BYTES, (idx + 1) * CHUNK_BYTES);
              await sendEncryptedInner({ ch: 'rpc_req_chunk', id, idx, data_b64: VibeCrypto.b64StdEncode(slice) }, cfg);
            }
            await sendEncryptedInner({ ch: 'rpc_req_end', id, total_chunks: totalChunks }, cfg);
          }
        } catch (err) {
          clearTimeout(timer); pendingRpc.delete(id); pendingRpcChunks.delete(id); resPromise.catch(() => {});
          throw err;
        }
        return resPromise;
      }

      function relayOpenSocket(pathOrQuery, cfg = null) {
        wsStreamCounter += 1;
        const sid = `w_${wsStreamCounter}`;
        const path = String(pathOrQuery || '/ws');
        const vs = {
          readyState: 0,
          onopen: null,
          onmessage: null,
          onclose: null,
          onerror: null,
          send(data) {
            if (this.readyState !== 1) return;
            sendEncryptedInner({ ch: 'ws_msg', sid, data: String(data) }, cfg).catch(() => {});
          },
          close(code = 1000, reason = '') {
            if (this.readyState >= 2) return;
            this.readyState = 2;
            virtualSockets.delete(sid);
            sendEncryptedInner({ ch: 'ws_close', sid, code, reason }, cfg).catch(() => {});
            this._emitClose(code, reason);
          },
          _emitOpen() {
            if (this.readyState !== 0) return;
            this.readyState = 1;
            if (typeof this.onopen === 'function') this.onopen({ type: 'open' });
          },
          _emitMessage(data) {
            if (this.readyState !== 1) return;
            if (typeof this.onmessage === 'function') this.onmessage({ type: 'message', data });
          },
          _emitClose(code, reason) {
            if (this.readyState === 3) return;
            this.readyState = 3;
            if (typeof this.onclose === 'function') this.onclose({ type: 'close', code, reason });
          },
        };

        virtualSockets.set(sid, vs);
        sendEncryptedInner({ ch: 'ws_open', sid, path }, cfg).catch((err) => {
          virtualSockets.delete(sid);
          if (typeof vs.onerror === 'function') vs.onerror(err);
          vs._emitClose(1006, 'relay_open_failed');
        });
        return vs;
      }

      async function relayFetchAssetBlobUrl(path, cfg = null) {
        const key = String(path || '');
        if (blobUrlCache.has(key)) return blobUrlCache.get(key);
        const res = await relayFetch(key, { method: 'GET' }, cfg);
        if (!res.ok) throw new Error(`Failed to fetch relay asset: ${res.status}`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        blobUrlCache.set(key, url);
        return url;
      }

      if (typeof VibeTransport !== 'undefined') {
        VibeTransport.registerDriver('relay', { fetch: relayFetch, openSocket: relayOpenSocket, fetchAssetBlobUrl: relayFetchAssetBlobUrl });
      }

      return { pairWithCode, pairWithCredentials, loadCredentials, clearCredentials, restoreFromBackup, disconnect, normalizeHttpBase, randId, isHostOnline: () => hostOnline };
    })();

    if (typeof window !== 'undefined') window.vibeRelay = VibeRelay;
