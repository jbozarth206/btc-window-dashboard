/* Offline shell + last-known-data fallback. Bump VERSION to force clients to refresh the shell. */
const VERSION = 'v10';
const SHELL = ['./', 'index.html', 'app.js', 'style.css', 'manifest.webmanifest', 'icons/icon-192.png', 'icons/apple-touch-icon.png'];
self.addEventListener('install', e => { e.waitUntil(caches.open('shell-' + VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => !k.endsWith(VERSION) && !k.startsWith('data-')).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (u.origin === location.origin) {            // app shell: cache first, refresh in background
    e.respondWith(caches.open('shell-' + VERSION).then(async c => {
      const hit = await c.match(e.request, {ignoreSearch: true});
      const net = fetch(e.request).then(r => { if (r.ok) c.put(e.request, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    }));
  } else if (u.hostname === 'raw.githubusercontent.com') {   // data JSON: network first, fall back to last copy
    e.respondWith(fetch(e.request).then(r => { const cp = r.clone(); caches.open('data-v1').then(c => c.put(u.origin + u.pathname, cp)); return r; })
      .catch(() => caches.open('data-v1').then(c => c.match(u.origin + u.pathname))));
  }
});
