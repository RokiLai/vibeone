(function (global) {
  'use strict';

  const BASE = '/relay/v2/account';
  const ENDPOINTS = Object.freeze({
    registerOptions: BASE + '/register/options',
    registerVerify: BASE + '/register/verify',
    loginOptions: BASE + '/login/options',
    loginVerify: BASE + '/login/verify',
    recoverOptions: BASE + '/recover/options',
    recoverVerify: BASE + '/recover/verify',
    me: BASE + '/me',
    revoke: BASE + '/revoke',
    renameSession: BASE + '/sessions/rename',
  });

  const KNOWN_CODES = new Set([
    'invalid_input', 'invalid_invite', 'invalid_recovery', 'invalid_credential',
    'expired', 'unauthorized', 'rate_limited', 'not_found',
    'unavailable', 'cancelled', 'unsupported',
  ]);

  const B64_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';
  const B64_MAP = new Int16Array(128).fill(-1);
  for (let i = 0; i < B64_CHARS.length; i += 1) B64_MAP[B64_CHARS.charCodeAt(i)] = i;

  function isPlainObject(v) {
    return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
  }

  function toText(v) {
    return v == null ? '' : String(v);
  }

  function makePasskeyError(code, message, status, detail, extra) {
    const safeCode = KNOWN_CODES.has(code) ? code : 'unavailable';
    const err = new Error(message || safeCode);
    err.name = 'PasskeyAccountError';
    err.code = safeCode;
    err.status = typeof status === 'number' ? status : 0;
    err.detail = typeof detail === 'string' ? detail : '';
    if (extra && typeof extra === 'object') {
      if (extra.cause !== undefined) err.cause = extra.cause;
      if (typeof extra.retry_after === 'number' && Number.isFinite(extra.retry_after)) {
        err.retry_after = extra.retry_after;
      }
    }
    return err;
  }

  function resolveHttpErrorCode(status, detail) {
    const raw = typeof detail === 'string' ? detail.trim().toLowerCase() : '';
    if (KNOWN_CODES.has(raw)) return raw;
    if (raw) {
      if (raw.includes('expired')) return 'expired';
      if (raw.includes('invalid_invite') || (raw.includes('invite') && /(invalid|used|wrong|mismatch|revoked)/.test(raw))) {
        return 'invalid_invite';
      }
      if (raw.includes('invalid_recovery') || (raw.includes('recovery') && /(invalid|used|wrong|mismatch|incorrect)/.test(raw))) {
        return 'invalid_recovery';
      }
      if (
        raw.includes('invalid_credential') ||
        (/(credential|passkey|signature|attestation|authenticator)/.test(raw) && /(invalid|mismatch|failed|unknown)/.test(raw))
      ) {
        return 'invalid_credential';
      }
      if (/(rate_limit|rate limit|too many|throttl)/.test(raw)) return 'rate_limited';
      if (/(unauthorized|unauthenticated|not logged in|auth required)/.test(raw)) return 'unauthorized';
      if (/(not_found|not found)/.test(raw)) return 'not_found';
      if (/(cancelled|canceled)/.test(raw)) return 'cancelled';
      if (/(unsupported|not supported)/.test(raw)) return 'unsupported';
      if (/(unavailable|service unavailable|timeout)/.test(raw)) return 'unavailable';
      if (/(invalid|bad request|missing|required)/.test(raw)) return 'invalid_input';
    }
    if (status === 400 || status === 422) return 'invalid_input';
    if (status === 401 || status === 403) return 'unauthorized';
    if (status === 404) return 'not_found';
    if (status === 410) return 'expired';
    if (status === 429) return 'rate_limited';
    return 'unavailable';
  }

  function mapWebAuthnError(err) {
    if (err && err.name === 'PasskeyAccountError' && KNOWN_CODES.has(err.code)) return err;
    const name = err && typeof err.name === 'string' ? err.name : '';
    const msg = err && typeof err.message === 'string' ? err.message.toLowerCase() : '';
    if (name === 'NotAllowedError' || name === 'AbortError') {
      return makePasskeyError('cancelled', 'webauthn_cancelled', 0, '', { cause: err });
    }
    if (name === 'NotSupportedError' || name === 'SecurityError' || name === 'ConstraintError') {
      return makePasskeyError('unsupported', 'webauthn_unsupported', 0, '', { cause: err });
    }
    if (name === 'InvalidStateError' || name === 'DataError' || name === 'EncodingError' || name === 'UnknownError') {
      return makePasskeyError('invalid_credential', 'invalid_credential', 0, '', { cause: err });
    }
    if (name === 'TypeError' && (msg.includes('not supported') || msg.includes('not a function'))) {
      return makePasskeyError('unsupported', 'webauthn_unsupported', 0, '', { cause: err });
    }
    return makePasskeyError('unavailable', 'webauthn_unavailable', 0, '', { cause: err });
  }

  function b64Val(code) {
    return code < 128 ? B64_MAP[code] : -1;
  }

  function base64UrlToBytes(input) {
    if (typeof input !== 'string') throw new Error('invalid_base64url');
    const s = input.trim();
    if (!s) return new Uint8Array(0);
    let pad = 0;
    while (pad < s.length && s.charCodeAt(s.length - 1 - pad) === 61) pad += 1;
    if (pad > 2 || (pad > 0 && s.length % 4 !== 0)) throw new Error('invalid_base64url');
    const rawLen = s.length - pad;
    if (rawLen % 4 === 1) throw new Error('invalid_base64url');

    const out = new Uint8Array((rawLen * 3) >> 2);
    let outPos = 0;
    let i = 0;
    const full = rawLen & ~3;
    while (i < full) {
      const c0 = b64Val(s.charCodeAt(i++));
      const c1 = b64Val(s.charCodeAt(i++));
      const c2 = b64Val(s.charCodeAt(i++));
      const c3 = b64Val(s.charCodeAt(i++));
      if ((c0 | c1 | c2 | c3) < 0) throw new Error('invalid_base64url');
      const n = (c0 << 18) | (c1 << 12) | (c2 << 6) | c3;
      out[outPos++] = (n >> 16) & 0xff;
      out[outPos++] = (n >> 8) & 0xff;
      out[outPos++] = n & 0xff;
    }
    const rem = rawLen - full;
    if (rem === 2) {
      const c0 = b64Val(s.charCodeAt(i++));
      const c1 = b64Val(s.charCodeAt(i++));
      if ((c0 | c1) < 0) throw new Error('invalid_base64url');
      out[outPos++] = ((c0 << 2) | (c1 >> 4)) & 0xff;
    } else if (rem === 3) {
      const c0 = b64Val(s.charCodeAt(i++));
      const c1 = b64Val(s.charCodeAt(i++));
      const c2 = b64Val(s.charCodeAt(i++));
      if ((c0 | c1 | c2) < 0) throw new Error('invalid_base64url');
      const n = (c0 << 12) | (c1 << 6) | c2;
      out[outPos++] = (n >> 10) & 0xff;
      out[outPos++] = (n >> 2) & 0xff;
    }
    return out;
  }

  function toUint8Array(input) {
    if (!input || typeof input !== 'object') return null;
    if (ArrayBuffer.isView(input)) {
      return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
    }
    if (input instanceof ArrayBuffer || Object.prototype.toString.call(input) === '[object ArrayBuffer]') {
      return new Uint8Array(input);
    }
    return null;
  }

  function bytesToBase64Url(input) {
    const bytes = toUint8Array(input);
    if (!bytes) throw new Error('invalid_binary');
    let out = '';
    let i = 0;
    const len = bytes.length;
    while (i + 2 < len) {
      const n = (bytes[i] << 16) | (bytes[i + 1] << 8) | bytes[i + 2];
      out += B64_CHARS[(n >> 18) & 63] + B64_CHARS[(n >> 12) & 63] + B64_CHARS[(n >> 6) & 63] + B64_CHARS[n & 63];
      i += 3;
    }
    const rem = len - i;
    if (rem === 1) {
      out += B64_CHARS[bytes[i] >> 2] + B64_CHARS[(bytes[i] & 3) << 4];
    } else if (rem === 2) {
      const n = (bytes[i] << 8) | bytes[i + 1];
      out += B64_CHARS[(n >> 10) & 63] + B64_CHARS[(n >> 4) & 63] + B64_CHARS[(n & 15) << 2];
    }
    return out;
  }

  function decodeRequiredBytes(val, status) {
    if (typeof val !== 'string' || !val.trim()) {
      throw makePasskeyError('unavailable', 'invalid_response', status, '');
    }
    let bytes;
    try {
      bytes = base64UrlToBytes(val);
    } catch (err) {
      throw makePasskeyError('unavailable', 'invalid_response', status, '', { cause: err });
    }
    if (!bytes.byteLength) throw makePasskeyError('unavailable', 'invalid_response', status, '');
    return bytes;
  }

  function encodeRequiredBytes(val) {
    let encoded;
    try {
      encoded = bytesToBase64Url(val);
    } catch (err) {
      throw makePasskeyError('invalid_credential', 'invalid_credential', 0, '', { cause: err });
    }
    if (!encoded) throw makePasskeyError('invalid_credential', 'invalid_credential', 0, '');
    return encoded;
  }

  function cleanNonNullProps(obj) {
    const out = {};
    const keys = Object.keys(obj);
    for (let i = 0; i < keys.length; i += 1) {
      const v = obj[keys[i]];
      if (v !== null && v !== undefined && v !== '') out[keys[i]] = v;
    }
    return out;
  }

  function convertDescriptorList(list, status) {
    if (!Array.isArray(list)) throw makePasskeyError('unavailable', 'invalid_response', status, '');
    return list.map((item) => {
      if (!isPlainObject(item)) throw makePasskeyError('unavailable', 'invalid_response', status, '');
      const desc = {
        type: typeof item.type === 'string' && item.type ? item.type : 'public-key',
        id: decodeRequiredBytes(item.id, status),
      };
      if (Array.isArray(item.transports)) {
        const transports = item.transports.filter((t) => typeof t === 'string' && t.length > 0);
        if (transports.length > 0) desc.transports = transports;
      }
      return desc;
    });
  }

  function applyCommonOptions(opts, pk) {
    if (typeof pk.timeout === 'number' && Number.isFinite(pk.timeout) && pk.timeout > 0) {
      opts.timeout = pk.timeout;
    }
    if (isPlainObject(pk.extensions)) {
      const ext = cleanNonNullProps(pk.extensions);
      if (Object.keys(ext).length > 0) opts.extensions = ext;
    }
    if (Array.isArray(pk.hints)) {
      const hints = pk.hints.filter((h) => typeof h === 'string' && h.length > 0);
      if (hints.length > 0) opts.hints = hints;
    }
    return opts;
  }

  function prepareCreationOptions(pk, status) {
    if (!isPlainObject(pk) || !isPlainObject(pk.user)) {
      throw makePasskeyError('unavailable', 'invalid_response', status, '');
    }
    const user = cleanNonNullProps(pk.user);
    user.id = decodeRequiredBytes(pk.user.id, status);
    if (typeof pk.user.name === 'string') user.name = pk.user.name;
    if (typeof pk.user.displayName === 'string') user.displayName = pk.user.displayName;
    else if (typeof user.name === 'string') user.displayName = user.name;

    const opts = { challenge: decodeRequiredBytes(pk.challenge, status), user };
    if (isPlainObject(pk.rp)) {
      const rp = cleanNonNullProps(pk.rp);
      if (typeof pk.rp.name === 'string') rp.name = pk.rp.name;
      if (Object.keys(rp).length > 0) opts.rp = rp;
    }
    if (Array.isArray(pk.pubKeyCredParams)) {
      opts.pubKeyCredParams = pk.pubKeyCredParams.map((p) => (isPlainObject(p) ? Object.assign({}, p) : p));
    }
    if (pk.excludeCredentials != null) opts.excludeCredentials = convertDescriptorList(pk.excludeCredentials, status);
    if (isPlainObject(pk.authenticatorSelection)) {
      const sel = cleanNonNullProps(pk.authenticatorSelection);
      if (Object.keys(sel).length > 0) opts.authenticatorSelection = sel;
    }
    if (typeof pk.attestation === 'string' && pk.attestation) opts.attestation = pk.attestation;
    return applyCommonOptions(opts, pk);
  }

  function prepareRequestOptions(pk, status) {
    if (!isPlainObject(pk)) throw makePasskeyError('unavailable', 'invalid_response', status, '');
    const opts = { challenge: decodeRequiredBytes(pk.challenge, status) };
    if (typeof pk.rpId === 'string' && pk.rpId) opts.rpId = pk.rpId;
    if (pk.allowCredentials != null) opts.allowCredentials = convertDescriptorList(pk.allowCredentials, status);
    if (typeof pk.userVerification === 'string' && pk.userVerification) opts.userVerification = pk.userVerification;
    return applyCommonOptions(opts, pk);
  }

  function extractCredentialId(cred) {
    if (cred && typeof cred.id === 'string' && cred.id.trim()) {
      return cred.id.trim().replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    }
    if (cred && cred.rawId) return encodeRequiredBytes(cred.rawId);
    throw makePasskeyError('invalid_credential', 'invalid_credential', 0, '');
  }

  async function readJsonSafe(res) {
    try {
      if (typeof res.text === 'function') {
        const text = await res.text();
        if (!text || !text.trim()) return { ok: false, data: null };
        return { ok: true, data: JSON.parse(text) };
      }
      if (typeof res.json === 'function') return { ok: true, data: await res.json() };
      return { ok: false, data: null };
    } catch (_) {
      return { ok: false, data: null };
    }
  }

  function readRetryAfter(res, data) {
    if (isPlainObject(data) && typeof data.retry_after === 'number' && Number.isFinite(data.retry_after)) {
      return data.retry_after;
    }
    if (res && res.headers && typeof res.headers.get === 'function') {
      const header = res.headers.get('retry-after');
      if (header !== null && header !== '') {
        const parsed = Number(header);
        if (Number.isFinite(parsed) && parsed >= 0) return parsed;
      }
    }
    return undefined;
  }

  function normalizeSessions(sessions) {
    if (!Array.isArray(sessions)) return null;
    const out = [];
    for (let i = 0; i < sessions.length; i += 1) {
      const s = sessions[i];
      if (!isPlainObject(s) || typeof s.session_id !== 'string' || typeof s.created_at !== 'number' || !Number.isFinite(s.created_at)) {
        return null;
      }
      const item = { session_id: s.session_id, current: Boolean(s.current), created_at: s.created_at };
      if (typeof s.label === 'string' && s.label) item.label = s.label;
      out.push(item);
    }
    return out;
  }

  function normalizeAccountState(data, status, requireRecoveryCode) {
    const sessions = normalizeSessions(data.sessions);
    const verifiedValid = data.email_verified === undefined || typeof data.email_verified === 'boolean';
    if (typeof data.email !== 'string' || !verifiedValid || !sessions) {
      throw makePasskeyError('unavailable', 'invalid_response', status, '');
    }
    const result = { email: data.email, email_verified: Boolean(data.email_verified), sessions };
    if (requireRecoveryCode) {
      if (typeof data.recovery_code !== 'string' || !data.recovery_code) {
        throw makePasskeyError('unavailable', 'invalid_response', status, '');
      }
      result.recovery_code = data.recovery_code;
    }
    return result;
  }

  function createPasskeyAccountApi(fetchFn, credentials) {
    let doFetch = null;
    if (typeof fetchFn === 'function') doFetch = fetchFn;
    else if (fetchFn === undefined && typeof global.fetch === 'function') doFetch = global.fetch.bind(global);
    if (!doFetch) throw new TypeError('createPasskeyAccountApi requires a fetch function');

    const hasExplicitCredentials = credentials !== undefined;

    function resolveCredentials(methodName) {
      if (!hasExplicitCredentials) {
        if (
          global.isSecureContext === false ||
          ('PublicKeyCredential' in global && !global.PublicKeyCredential) ||
          (typeof global.document !== 'undefined' && typeof global.PublicKeyCredential === 'undefined')
        ) {
          throw makePasskeyError('unsupported', 'webauthn_unsupported', 0, '');
        }
      }
      const container = hasExplicitCredentials
        ? credentials
        : (global.navigator && global.navigator.credentials) ||
          (typeof navigator !== 'undefined' && navigator ? navigator.credentials : null);
      if (!container || typeof container[methodName] !== 'function') {
        throw makePasskeyError('unsupported', 'webauthn_unsupported', 0, '');
      }
      return container;
    }

    async function request(url, method, payload) {
      const init = {
        method,
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      };
      if (method === 'POST') {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(payload === undefined ? {} : payload);
      }
      let res;
      try {
        res = await doFetch(url, init);
      } catch (err) {
        throw makePasskeyError('unavailable', 'network_error', 0, '', { cause: err });
      }
      if (!res || typeof res !== 'object') {
        throw makePasskeyError('unavailable', 'invalid_response', 0, '');
      }
      const status = typeof res.status === 'number' ? res.status : res.ok ? 200 : 500;
      const parsed = await readJsonSafe(res);
      const data = parsed.ok ? parsed.data : null;
      if (!res.ok) {
        const detail = isPlainObject(data) && typeof data.detail === 'string' ? data.detail : '';
        const code = resolveHttpErrorCode(status, detail);
        throw makePasskeyError(code, detail || code, status, detail, {
          retry_after: readRetryAfter(res, data),
        });
      }
      if (!parsed.ok || !isPlainObject(data)) {
        throw makePasskeyError('unavailable', 'invalid_response', status, '');
      }
      return { status, data };
    }

    async function runAuthFlow(mode, optionsUrl, verifyUrl, optionsPayload) {
      const isCreate = mode === 'create';
      const creds = resolveCredentials(mode);
      const optRes = await request(optionsUrl, 'POST', optionsPayload);
      const challengeId = optRes.data.challenge_id;
      if (typeof challengeId !== 'string' || !challengeId) {
        throw makePasskeyError('unavailable', 'invalid_response', optRes.status, '');
      }
      const publicKey = isCreate
        ? prepareCreationOptions(optRes.data.publicKey, optRes.status)
        : prepareRequestOptions(optRes.data.publicKey, optRes.status);
      let cred;
      try {
        cred = isCreate ? await creds.create({ publicKey }) : await creds.get({ publicKey });
      } catch (err) {
        throw mapWebAuthnError(err);
      }
      if (!cred) throw makePasskeyError('cancelled', 'webauthn_cancelled', 0, '');
      if (typeof cred !== 'object' || !cred.response || typeof cred.response !== 'object') {
        throw makePasskeyError('invalid_credential', 'invalid_credential', 0, '');
      }
      const verifyPayload = isCreate
        ? {
            challenge_id: challengeId,
            id: extractCredentialId(cred),
            clientDataJSON: encodeRequiredBytes(cred.response.clientDataJSON),
            attestationObject: encodeRequiredBytes(cred.response.attestationObject),
          }
        : {
            challenge_id: challengeId,
            id: extractCredentialId(cred),
            clientDataJSON: encodeRequiredBytes(cred.response.clientDataJSON),
            authenticatorData: encodeRequiredBytes(cred.response.authenticatorData),
            signature: encodeRequiredBytes(cred.response.signature),
          };
      const verRes = await request(verifyUrl, 'POST', verifyPayload);
      return normalizeAccountState(verRes.data, verRes.status, isCreate);
    }

    return {
      async register(email, invite) {
        return runAuthFlow('create', ENDPOINTS.registerOptions, ENDPOINTS.registerVerify, {
          email: toText(email),
          invite: toText(invite),
        });
      },

      async recover(email, recovery_code) {
        return runAuthFlow('create', ENDPOINTS.recoverOptions, ENDPOINTS.recoverVerify, {
          email: toText(email),
          recovery_code: toText(recovery_code),
        });
      },

      async login(email) {
        return runAuthFlow('get', ENDPOINTS.loginOptions, ENDPOINTS.loginVerify, {
          email: toText(email),
        });
      },

      async me() {
        const res = await request(ENDPOINTS.me, 'GET');
        return normalizeAccountState(res.data, res.status, false);
      },

      async revoke(session_id) {
        const res = await request(ENDPOINTS.revoke, 'POST', { session_id: toText(session_id) });
        if (res.data.ok !== true) throw makePasskeyError('unavailable', 'invalid_response', res.status, '');
        return { ok: true };
      },

      async renameSession(session_id, label) {
        const res = await request(ENDPOINTS.renameSession, 'POST', { session_id: toText(session_id), label: toText(label) });
        if (res.data.ok !== true) throw makePasskeyError('unavailable', 'invalid_response', res.status, '');
        return { ok: true, session_id: toText(res.data.session_id || session_id), label: toText(res.data.label || label) };
      },
    };
  }

  global.createPasskeyAccountApi = createPasskeyAccountApi;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { createPasskeyAccountApi };
  }
})(typeof window !== 'undefined' ? window : globalThis);
