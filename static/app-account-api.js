(function (global) {
  'use strict';

  const ENDPOINTS = Object.freeze({
    code: '/relay/v2/account/code',
    verify: '/relay/v2/account/verify',
    me: '/relay/v2/account/me',
    revoke: '/relay/v2/account/revoke',
  });

  const KNOWN_CODES = new Set([
    'invalid_input',
    'invalid_code',
    'expired',
    'rate_limited',
    'unauthorized',
    'unavailable',
    'not_found',
  ]);

  function makeAccountError(code, message, status, detail, extra) {
    const err = new Error(message || code);
    err.name = 'AccountApiError';
    err.code = KNOWN_CODES.has(code) ? code : 'unavailable';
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

  function resolveErrorCode(status, detail) {
    const raw = typeof detail === 'string' ? detail.trim().toLowerCase() : '';
    if (KNOWN_CODES.has(raw)) return raw;

    if (raw) {
      if (raw.includes('expired')) return 'expired';
      if (
        raw.includes('invalid_code') ||
        (raw.includes('code') &&
          (raw.includes('invalid') || raw.includes('wrong') || raw.includes('mismatch') || raw.includes('incorrect')))
      ) {
        return 'invalid_code';
      }
      if (raw.includes('rate_limit') || raw.includes('rate limit') || raw.includes('too many') || raw.includes('throttl')) {
        return 'rate_limited';
      }
      if (
        raw.includes('unauthorized') ||
        raw.includes('unauthenticated') ||
        raw.includes('not logged in') ||
        raw.includes('auth required')
      ) {
        return 'unauthorized';
      }
      if (raw.includes('not_found') || raw.includes('not found')) return 'not_found';
      if (raw.includes('unavailable') || raw.includes('service unavailable') || raw.includes('timeout')) {
        return 'unavailable';
      }
      if (raw.includes('invalid') || raw.includes('bad request') || raw.includes('missing') || raw.includes('required')) {
        return 'invalid_input';
      }
    }

    if (status === 400 || status === 422) return 'invalid_input';
    if (status === 401 || status === 403) return 'unauthorized';
    if (status === 404) return 'not_found';
    if (status === 410) return 'expired';
    if (status === 429) return 'rate_limited';
    if (status >= 500) return 'unavailable';
    return 'unavailable';
  }

  async function readJsonSafe(res) {
    try {
      if (typeof res.text === 'function') {
        const text = await res.text();
        if (!text || !text.trim()) return { ok: false, data: null };
        return { ok: true, data: JSON.parse(text) };
      }
      if (typeof res.json === 'function') {
        return { ok: true, data: await res.json() };
      }
      return { ok: false, data: null };
    } catch (_) {
      return { ok: false, data: null };
    }
  }

  function readRetryAfter(res, data) {
    if (data && typeof data === 'object' && typeof data.retry_after === 'number' && Number.isFinite(data.retry_after)) {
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
    for (const item of sessions) {
      if (
        !item ||
        typeof item !== 'object' ||
        typeof item.session_id !== 'string' ||
        typeof item.created_at !== 'number' ||
        !Number.isFinite(item.created_at)
      ) {
        return null;
      }
      out.push({
        session_id: item.session_id,
        current: Boolean(item.current),
        created_at: item.created_at,
      });
    }
    return out;
  }

  function createAccountApi(fetchFn) {
    let doFetch = null;
    if (typeof fetchFn === 'function') {
      doFetch = fetchFn;
    } else if (fetchFn == null && typeof global.fetch === 'function') {
      doFetch = global.fetch.bind(global);
    }
    if (!doFetch) {
      throw new TypeError('createAccountApi requires a fetch function');
    }

    async function request(url, method, payload) {
      const init = {
        method,
        credentials: 'same-origin',
        cache: 'no-store',
        headers: {
          Accept: 'application/json',
        },
      };
      if (method === 'POST') {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(payload === undefined ? {} : payload);
      }

      let res;
      try {
        res = await doFetch(url, init);
      } catch (err) {
        const msg = err && typeof err.message === 'string' && err.message ? err.message : 'network_error';
        throw makeAccountError('unavailable', msg, 0, '', { cause: err });
      }

      if (!res || typeof res !== 'object') {
        throw makeAccountError('unavailable', 'invalid_response', 0, '');
      }

      const status = typeof res.status === 'number' ? res.status : (res.ok ? 200 : 500);
      const parsed = await readJsonSafe(res);
      const data = parsed.ok ? parsed.data : null;

      if (!res.ok) {
        const detail = data && typeof data === 'object' && typeof data.detail === 'string' ? data.detail : '';
        const code = resolveErrorCode(status, detail);
        const retryAfter = readRetryAfter(res, data);
        throw makeAccountError(code, detail || code, status, detail, { retry_after: retryAfter });
      }

      if (!parsed.ok || !data || typeof data !== 'object' || Array.isArray(data)) {
        throw makeAccountError('unavailable', 'invalid_response', status, '');
      }
      return { status, data };
    }

    return {
      async requestCode(email, invite) {
        const { status, data } = await request(ENDPOINTS.code, 'POST', {
          email: email == null ? '' : String(email),
          invite: invite == null ? '' : String(invite),
        });
        if (typeof data.challenge_id !== 'string' || typeof data.retry_after !== 'number' || !Number.isFinite(data.retry_after)) {
          throw makeAccountError('unavailable', 'invalid_response', status, '');
        }
        return {
          challenge_id: data.challenge_id,
          retry_after: data.retry_after,
        };
      },

      async verify(challenge_id, code) {
        const { status, data } = await request(ENDPOINTS.verify, 'POST', {
          challenge_id: challenge_id == null ? '' : String(challenge_id),
          code: code == null ? '' : String(code),
        });
        const sessions = normalizeSessions(data.sessions);
        if (typeof data.email !== 'string' || !sessions) {
          throw makeAccountError('unavailable', 'invalid_response', status, '');
        }
        return {
          email: data.email,
          sessions,
        };
      },

      async me() {
        const { status, data } = await request(ENDPOINTS.me, 'GET');
        const sessions = normalizeSessions(data.sessions);
        if (typeof data.email !== 'string' || !sessions) {
          throw makeAccountError('unavailable', 'invalid_response', status, '');
        }
        return {
          email: data.email,
          sessions,
        };
      },

      async revoke(session_id) {
        const { status, data } = await request(ENDPOINTS.revoke, 'POST', {
          session_id: session_id == null ? '' : String(session_id),
        });
        if (data.ok !== true) {
          throw makeAccountError('unavailable', 'invalid_response', status, '');
        }
        return { ok: true };
      },
    };
  }

  global.createAccountApi = createAccountApi;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { createAccountApi };
  }
})(typeof window !== 'undefined' ? window : globalThis);
