// Same-origin /relay/v2/devices API client (account cookie auth, no local storage).
(function initDevicesApi(global) {
  'use strict';

  const BASE = '/relay/v2/devices';

  function makeError(code, status) {
    const err = new Error(code || 'unavailable');
    err.code = code || 'unavailable';
    if (status) err.status = status;
    return err;
  }

  function createDevicesApi(fetchFn) {
    const doFetch = typeof fetchFn === 'function' ? fetchFn : global.fetch.bind(global);

    async function request(method, path, body) {
      const opts = {
        method,
        credentials: 'same-origin',
        headers: {},
      };
      if (method === 'POST') {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body || {});
      }
      let res;
      try {
        res = await doFetch(BASE + path, opts);
      } catch (_) {
        throw makeError('unavailable', 0);
      }
      let data = null;
      try {
        data = await res.json();
      } catch (_) {
        data = null;
      }
      if (!res.ok) {
        const detail = data && typeof data.detail === 'string' ? data.detail : '';
        if (detail) throw makeError(detail, res.status);
        if (res.status === 401) throw makeError('unauthorized', 401);
        if (res.status === 429) throw makeError('rate_limited', 429);
        if (res.status === 404) throw makeError('not_found', 404);
        throw makeError('unavailable', res.status);
      }
      return data || {};
    }

    return {
      list() {
        return request('GET', '');
      },
      previewBind(code) {
        const clean = String(code || '').trim();
        if (!clean) return Promise.reject(makeError('invalid_input', 400));
        return request('POST', '/bind/preview', { code: clean });
      },
      claimBind(code) {
        const clean = String(code || '').trim();
        if (!clean) return Promise.reject(makeError('invalid_input', 400));
        return request('POST', '/bind/claim', { code: clean });
      },
      rename(bindingId, name) {
        const bid = String(bindingId || '').trim();
        const clean = String(name || '').trim();
        if (!bid || !clean) return Promise.reject(makeError('invalid_input', 400));
        return request('POST', `/${encodeURIComponent(bid)}/rename`, { name: clean });
      },
      unbind(bindingId) {
        const bid = String(bindingId || '').trim();
        if (!bid) return Promise.reject(makeError('invalid_input', 400));
        return request('POST', `/${encodeURIComponent(bid)}/unbind`, {});
      },
      authorize(bindingId) {
        const bid = String(bindingId || '').trim();
        if (!bid) return Promise.reject(makeError('invalid_input', 400));
        return request('POST', `/${encodeURIComponent(bid)}/authorize`, {});
      },
    };
  }

  global.createDevicesApi = createDevicesApi;
})(typeof window !== 'undefined' ? window : globalThis);
