// On-demand lightweight E2EE fetcher for listing accounts (/api/profiles) on other online Relay computers.
(function initRelayProfileFetcher(global) {
  if (typeof document === 'undefined' || document.body?.dataset?.vibeoneRelay !== '1') return;

  const TIMEOUT_MS = 10000;

  async function rpcDevice(device, api, method, path, bodyObj, parseList) {
    const grant = await api.authorize(device.binding_id);
    if (!grant || !grant.ok || grant.binding_id !== device.binding_id || grant.host_id !== device.host_id) {
      throw new Error('authorize_failed');
    }
    const pair = await VibeCrypto.generateKeypair();
    const wsUrl = location.origin.replace(/^http/, 'ws') + '/relay/v2/client';

    return new Promise((resolve, reject) => {
      const sock = new WebSocket(wsUrl);
      let aesKey = null;
      let settled = false;
      let decryptQueue = Promise.resolve();
      let chunks = null;
      const done = (err, val) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        try { sock.close(1000, 'profiles_done'); } catch (_) {}
        if (err) reject(err);
        else resolve(val);
      };
      const timer = setTimeout(() => done(new Error('profiles_timeout')), TIMEOUT_MS);

      const parsePayload = (meta, bytes) => {
        const raw = bytes || (meta.body_b64 ? VibeCrypto.b64StdDecode(meta.body_b64) : new Uint8Array(0));
        const status = Number(meta.status || 200);
        if (status < 200 || status >= 300) {
          let detail = '';
          try { detail = JSON.parse(VibeCrypto.utf8Decode(raw)); } catch (_) {}
          const err = new Error((detail && detail.detail) || ('profiles_http_' + status));
          err.status = status;
          err.data = detail;
          return done(err);
        }
        try {
          const data = raw.length ? JSON.parse(VibeCrypto.utf8Decode(raw)) : {};
          if (!parseList) return done(null, data);
          const list = Array.isArray(data.profiles)
            ? data.profiles.filter(p => p && p.name !== 'muse' && p.backend !== 'muse')
            : [];
          done(null, list);
        } catch (err) {
          done(err);
        }
      };

      sock.onopen = () => {
        sock.send(JSON.stringify({
          type: 'client_hello',
          binding_id: device.binding_id,
          device_id: device.host_id,
          public_key_b64: pair.publicKeyB64,
          label: 'VibeOne Profile Peek',
        }));
      };

      sock.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch (_) { return; }
        if (msg.type === 'frame') {
          decryptQueue = decryptQueue.then(async () => {
            if (!aesKey || settled) return;
            try {
              const inner = await VibeCrypto.decryptFrame(aesKey, msg);
              if (!inner) return;
              if (inner.ch === 'rpc_res') {
                parsePayload(inner);
              } else if (inner.ch === 'rpc_res_start') {
                chunks = { status: inner.status, total: Number(inner.total_chunks || 0), map: new Map() };
              } else if (inner.ch === 'rpc_res_chunk' && chunks) {
                chunks.map.set(Number(inner.idx || 0), VibeCrypto.b64StdDecode(inner.data_b64 || ''));
              } else if (inner.ch === 'rpc_res_end' && chunks) {
                let len = 0;
                const parts = [];
                for (let i = 0; i < chunks.total; i += 1) {
                  const p = chunks.map.get(i) || new Uint8Array(0);
                  parts.push(p);
                  len += p.length;
                }
                const merged = new Uint8Array(len);
                let off = 0;
                parts.forEach(p => { merged.set(p, off); off += p.length; });
                parsePayload(chunks, merged);
              }
            } catch (err) {
              done(err);
            }
          });
          return;
        }
        if (msg.type === 'client_ready') {
          if (msg.device_id !== device.host_id || !msg.client_id || !msg.host_pub_b64) return done(new Error('invalid_ready'));
          decryptQueue = decryptQueue.then(async () => {
            try {
              const priv = await VibeCrypto.importPrivateKey(pair.privateJwk);
              aesKey = await VibeCrypto.deriveSessionKey(priv, pair.publicKeyB64, msg.host_pub_b64, device.host_id);
              const env = await VibeCrypto.encryptFrame(
                aesKey,
                { ch: 'rpc_req', id: 'p_1', method, path, headers: bodyObj ? { 'Content-Type': 'application/json' } : {}, body_b64: bodyObj ? VibeCrypto.b64StdEncode(VibeCrypto.utf8Encode(JSON.stringify(bodyObj))) : '' },
                { deviceId: device.host_id, clientId: msg.client_id, seq: 1 }
              );
              sock.send(JSON.stringify(env));
            } catch (err) {
              done(err);
            }
          });
        } else if (msg.type === 'host_offline' || msg.type === 'client_rejected') {
          done(new Error(msg.type));
        }
      };

      sock.onerror = () => done(new Error('ws_error'));
      sock.onclose = () => done(new Error('ws_closed'));
    });
  }

  const fetchDeviceProfiles = (device, api) => rpcDevice(device, api, 'GET', '/api/profiles', null, true);
  const deviceAction = (device, api, path, body) => rpcDevice(device, api, 'POST', path, body, false);

  global.VibeRelayProfiles = { fetchDeviceProfiles, deviceAction };
})(window);
