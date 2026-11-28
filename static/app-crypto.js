    // =========================================================================
    // Browser Web Crypto E2EE Primitives (ECDH P-256 + HKDF-SHA256 + AES-256-GCM)
    // Byte-for-byte compatible with vibeone/relay_crypto.py
    // =========================================================================
    const VibeCrypto = (() => {
      const PROTOCOL_SALT_PREFIX = 'vibeone-relay-v1';
      const PROTOCOL_INFO_PREFIX = 'vibeone-relay-aes256gcm';
      const encoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;
      const decoder = typeof TextDecoder !== 'undefined' ? new TextDecoder() : null;

      function utf8Encode(str) {
        if (encoder) return encoder.encode(String(str || ''));
        const s = unescape(encodeURIComponent(String(str || '')));
        const out = new Uint8Array(s.length);
        for (let i = 0; i < s.length; i += 1) out[i] = s.charCodeAt(i);
        return out;
      }

      function utf8Decode(bytes) {
        const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
        if (decoder) return decoder.decode(u8);
        let s = '';
        for (let i = 0; i < u8.length; i += 1) s += String.fromCharCode(u8[i]);
        return decodeURIComponent(escape(s));
      }

      function b64urlEncode(bytes) {
        const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
        let bin = '';
        const chunk = 0x8000;
        for (let i = 0; i < u8.length; i += chunk) {
          bin += String.fromCharCode.apply(null, u8.subarray(i, i + chunk));
        }
        return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
      }

      function b64urlDecode(str) {
        const s = String(str || '').trim().replace(/-/g, '+').replace(/_/g, '/');
        const pad = '='.repeat((4 - (s.length % 4)) % 4);
        const bin = atob(s + pad);
        const out = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
        return out;
      }

      function b64StdEncode(bytes) {
        const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
        let bin = '';
        const chunk = 0x8000;
        for (let i = 0; i < u8.length; i += chunk) {
          bin += String.fromCharCode.apply(null, u8.subarray(i, i + chunk));
        }
        return btoa(bin);
      }

      function b64StdDecode(str) {
        const bin = atob(String(str || ''));
        const out = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
        return out;
      }

      function getSubtle() {
        const c = typeof crypto !== 'undefined' ? crypto : (typeof window !== 'undefined' ? window.crypto : null);
        if (!c || !c.subtle) {
          throw new Error('Web Crypto API is unavailable (requires HTTPS or localhost)');
        }
        return c;
      }

      async function generateKeypair() {
        const c = getSubtle();
        const kp = await c.subtle.generateKey(
          { name: 'ECDH', namedCurve: 'P-256' },
          true,
          ['deriveBits']
        );
        const rawPub = new Uint8Array(await c.subtle.exportKey('raw', kp.publicKey));
        const privateJwk = await c.subtle.exportKey('jwk', kp.privateKey);
        return {
          privateKey: kp.privateKey,
          publicKeyB64: b64urlEncode(rawPub),
          privateJwk,
        };
      }

      async function importPrivateKey(jwk) {
        const c = getSubtle();
        return c.subtle.importKey(
          'jwk',
          jwk,
          { name: 'ECDH', namedCurve: 'P-256' },
          false,
          ['deriveBits']
        );
      }

      async function importPublicKeyB64(pubB64) {
        const c = getSubtle();
        const raw = b64urlDecode(pubB64);
        return c.subtle.importKey(
          'raw',
          raw,
          { name: 'ECDH', namedCurve: 'P-256' },
          false,
          []
        );
      }

      async function deriveSessionKey(privateKey, myPubB64, peerPubB64, deviceId) {
        const c = getSubtle();
        const peerPub = await importPublicKeyB64(peerPubB64);
        const sharedBits = await c.subtle.deriveBits(
          { name: 'ECDH', public: peerPub },
          privateKey,
          256
        );

        const pair = [String(myPubB64), String(peerPubB64)].sort();
        const saltMaterial = utf8Encode(`${PROTOCOL_SALT_PREFIX}|${pair[0]}|${pair[1]}`);
        const salt = new Uint8Array(await c.subtle.digest('SHA-256', saltMaterial));
        const info = utf8Encode(`${PROTOCOL_INFO_PREFIX}|${deviceId}`);

        const hkdfKey = await c.subtle.importKey('raw', sharedBits, 'HKDF', false, ['deriveKey']);
        return c.subtle.deriveKey(
          { name: 'HKDF', hash: 'SHA-256', salt, info },
          hkdfKey,
          { name: 'AES-GCM', length: 256 },
          false,
          ['encrypt', 'decrypt']
        );
      }

      function buildFrameAad(deviceId, clientId, seq) {
        return utf8Encode(`${deviceId}|${clientId}|${Number(seq)}`);
      }

      async function encryptFrame(aesKey, payload, { deviceId, clientId, seq }) {
        const c = getSubtle();
        const iv = new Uint8Array(12);
        c.getRandomValues(iv);
        const aad = buildFrameAad(deviceId, clientId, seq);
        const plaintext = utf8Encode(JSON.stringify(payload));
        const ct = await c.subtle.encrypt(
          { name: 'AES-GCM', iv, additionalData: aad },
          aesKey,
          plaintext
        );
        return {
          type: 'frame',
          device_id: deviceId,
          client_id: clientId,
          seq: Number(seq),
          iv: b64urlEncode(iv),
          ct: b64urlEncode(new Uint8Array(ct)),
        };
      }

      async function decryptFrame(aesKey, envelope) {
        const c = getSubtle();
        const deviceId = String(envelope.device_id || '');
        const clientId = String(envelope.client_id || '');
        const seq = Number(envelope.seq || 0);
        const iv = b64urlDecode(envelope.iv || '');
        const ct = b64urlDecode(envelope.ct || '');
        const aad = buildFrameAad(deviceId, clientId, seq);
        const plainBuf = await c.subtle.decrypt(
          { name: 'AES-GCM', iv, additionalData: aad },
          aesKey,
          ct
        );
        return JSON.parse(utf8Decode(new Uint8Array(plainBuf)));
      }

      return {
        b64urlEncode,
        b64urlDecode,
        b64StdEncode,
        b64StdDecode,
        utf8Encode,
        utf8Decode,
        generateKeypair,
        importPrivateKey,
        deriveSessionKey,
        encryptFrame,
        decryptFrame,
      };
    })();

    if (typeof window !== 'undefined') {
      window.vibeCrypto = VibeCrypto;
    }
