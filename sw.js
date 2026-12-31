// VibeOne Service Worker — Offline App Shell Cache & Web Push Notifications (iOS 16.4+ PWA / Android / Desktop)

const CACHE_NAME = 'vibeone-shell-v4';
const PRECACHE_URLS = [
  '/',
  '/manifest.json?v=3',
  '/favicon.png?v=3',
  '/icon-192.png?v=3',
  '/apple-touch-icon.png?v=3',
  '/vendor/tailwind.min.css',
  '/vendor/github-dark.min.css',
  '/vendor/purify.min.js',
  '/vendor/marked.min.js',
  '/vendor/highlight.min.js',
  '/vendor/katex.min.css',
  '/vendor/katex.min.js',
  '/static/app.css',
  '/static/app.bundle.js',
];

const CACHE_FIRST_PREFIXES = ['/vendor/'];
const CACHE_FIRST_PATHS = new Set([
  '/manifest.json',
  '/favicon.png',
  '/favicon.ico',
  '/icon-192.png',
  '/icon-512.png',
  '/apple-touch-icon.png',
  '/icon.svg',
]);

function fetchWithTimeout(input, timeoutMs, extraInit) {
  const url = typeof input === 'string' ? input : input.url;
  const init = Object.assign({ credentials: 'same-origin' }, extraInit || {});
  if (typeof AbortController !== 'function' || !timeoutMs) {
    return fetch(url, init);
  }
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  init.signal = ctrl.signal;
  return fetch(url, init).finally(() => clearTimeout(timer));
}

function extractVersionedAssets(htmlText) {
  const re = /(?:src|href)=["'](\/(?:static|vendor)\/[^"'\s?#]+\?v=[A-Za-z0-9_-]+)["']/g;
  const seen = new Set();
  const out = [];
  let m;
  while ((m = re.exec(String(htmlText || ''))) !== null) {
    if (!seen.has(m[1])) {
      seen.add(m[1]);
      out.push(m[1]);
    }
  }
  return out;
}

async function warmAndCommitNavigation(htmlResp) {
  if (!htmlResp || !htmlResp.ok) return;
  const htmlForCache = htmlResp.clone();
  const htmlText = await htmlResp.clone().text();
  const assets = extractVersionedAssets(htmlText);
  const cache = await caches.open(CACHE_NAME);

  for (const assetUrl of assets) {
    const hit = await cache.match(assetUrl);
    if (!hit) {
      const r = await fetchWithTimeout(assetUrl, 12000);
      if (!r || !r.ok) {
        throw new Error(`Warm asset failed: ${assetUrl} (${r ? r.status : 0})`);
      }
      await cache.put(assetUrl, r);
    }
  }

  await cache.put('/', htmlForCache);

  if (typeof cache.keys === 'function' && typeof cache.delete === 'function') {
    const origin = (self.location && self.location.origin) || 'http://localhost';
    const activeSet = new Set(assets);
    const activePaths = new Set(assets.map((u) => new URL(u, origin).pathname));
    const keys = await cache.keys();
    await Promise.all(
      keys.map((req) => {
        try {
          const u = new URL(req.url, origin);
          if (
            activePaths.has(u.pathname) &&
            u.searchParams.has('v') &&
            !activeSet.has(u.pathname + u.search)
          ) {
            return cache.delete(req);
          }
        } catch (_) {}
        return null;
      })
    );
  }
}

function fetchAndCacheOrFallback(event, request, fallbackKey, timeoutMs) {
  let netResp = null;
  return fetchWithTimeout(request.url, timeoutMs)
    .then((resp) => {
      netResp = resp;
      if (resp && resp.ok) {
        const copy = resp.clone();
        event.waitUntil(
          caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)).catch(() => {})
        );
        return resp;
      }
      throw new Error(`HTTP ${resp ? resp.status : 0}`);
    })
    .catch((err) =>
      caches.match(fallbackKey).then((fb) => {
        if (fb) return fb;
        if (netResp) return netResp;
        throw err;
      })
    );
}

function cacheFirstWithFallback(event, request, fallbackKey, timeoutMs) {
  return caches.match(request).then(
    (cached) => cached || fetchAndCacheOrFallback(event, request, fallbackKey, timeoutMs)
  );
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .catch(() => {})
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  const { pathname } = url;
  if (
    pathname.startsWith('/api/') ||
    pathname === '/ws' ||
    pathname.startsWith('/uploads/') ||
    pathname === '/sw.js'
  ) {
    return;
  }

  // Navigation / index.html: Stale-While-Revalidate + atomic background warming
  if (request.mode === 'navigate' || pathname === '/') {
    const revalidate = () =>
      fetchWithTimeout('/', 10000, { cache: 'no-cache' })
        .then((resp) => {
          if (!resp || !resp.ok) throw new Error(`HTTP ${resp ? resp.status : 0}`);
          return warmAndCommitNavigation(resp).then(() => resp);
        });

    event.respondWith(
      caches.match('/').then((cached) => {
        if (cached) {
          event.waitUntil(revalidate().catch(() => {}));
          return cached;
        }
        let netResp = null;
        return fetchWithTimeout('/', 12000, { cache: 'no-cache' })
          .then((resp) => {
            netResp = resp;
            if (resp && resp.ok) {
              event.waitUntil(warmAndCommitNavigation(resp.clone()).catch(() => {}));
              return resp;
            }
            throw new Error(`HTTP ${resp ? resp.status : 0}`);
          })
          .catch((err) =>
            caches.match('/').then((c) => c || caches.match(request)).then((fb) => {
              if (fb) return fb;
              if (netResp) return netResp;
              throw err;
            })
          );
      })
    );
    return;
  }

  // App static assets (/static/*):
  // - Versioned (?v=<hash>) assets use Cache-First with unversioned fallback
  // - Unversioned assets use Network-First (4s timeout) with offline cache fallback
  if (pathname.startsWith('/static/')) {
    event.respondWith(
      url.searchParams.has('v')
        ? cacheFirstWithFallback(event, request, pathname, 10000)
        : fetchAndCacheOrFallback(event, request, request, 4000)
    );
    return;
  }

  // Vendor & icons: Cache-First with unversioned network-error fallback
  if (
    CACHE_FIRST_PREFIXES.some((p) => pathname.startsWith(p)) ||
    CACHE_FIRST_PATHS.has(pathname)
  ) {
    event.respondWith(cacheFirstWithFallback(event, request, pathname, 10000));
  }
});

self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (_) {
    payload = { title: 'VibeOne', body: event.data ? event.data.text() : '有新的会话动态' };
  }

  const title = payload.title || 'VibeOne';
  const options = {
    body: payload.body || '任务状态已更新',
    icon: '/icon-192.png?v=3',
    badge: '/icon-192.png?v=3',
    tag: payload.tag || (payload.session_id ? `vibeone-${payload.session_id}` : 'vibeone'),
    renotify: true,
    data: {
      url: payload.url || '/',
      device_id: payload.device_id || '',
      cloud: Boolean(payload.cloud),
      session_id: payload.session_id || '',
      profile: payload.profile || '',
    },
  };

  // IMPORTANT (iOS WebKit requirement): always showNotification() on push events
  // to avoid Apple revoking the push subscription; foreground suppression is handled server-side.
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const targetSid = data.session_id || '';
  const targetProfile = data.profile || '';
  const targetDevice = data.device_id || '';
  const targetCloud = Boolean(data.cloud);
  const qs = [];
  if (targetCloud) qs.push('cloud=1');
  else if (targetDevice) qs.push(`device=${encodeURIComponent(targetDevice)}`);
  if (targetProfile && !targetCloud) qs.push(`profile=${encodeURIComponent(targetProfile)}`);
  if (targetSid) {
    qs.push('view=session');
    qs.push(`session=${encodeURIComponent(targetSid)}`);
  }
  const targetUrl = qs.length ? `/?${qs.join('&')}` : (data.url || '/');

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if ('focus' in client) {
          try {
            client.postMessage({
              type: 'open_session',
              device_id: targetDevice,
              cloud: targetCloud,
              session_id: targetSid,
              profile: targetProfile,
            });
          } catch (_) {}
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return null;
    })
  );
});
