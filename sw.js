// The Crate on the iPhone: keeps the page itself on the phone so it opens with no connection.
// Songs taken along live in the "crate-audio" cache (m.html puts them there); the Mac's API is never cached here.
const SHELL = 'crate-shell-v3', WAIT = 4000, FILES = ['/m/', '/m/manifest.webmanifest', '/icon.png', '/icon.svg', '/apple-touch-icon.png'];
self.addEventListener('install', e => { e.waitUntil(caches.open(SHELL).then(c => c.addAll(FILES)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('crate-shell-') && k !== SHELL).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  if (u.pathname === '/m/aac') {  // a song taken along: from the phone first
    e.respondWith(caches.open('crate-audio').then(c => c.match(e.request)).then(r => r || fetch(e.request)));
    return;
  }
  const key = u.pathname === '/m' || u.pathname === '/m/' ? '/m/' : u.pathname;
  if (!FILES.includes(key)) return;
  // the newest page when the Mac answers soon, else the one kept (a Mac asleep or away over Tailscale never answers);
  // a late answer is still kept for next time
  const net = fetch(e.request).then(r => {
    if (r.ok) { const copy = r.clone(); return caches.open(SHELL).then(c => c.put(key, copy)).then(() => r, () => r); }
    return r;
  });
  const late = new Promise((ok, no) => setTimeout(() => no(new Error('no answer')), WAIT));
  // (an answer that is no page, the server down or its day used up: the kept one too)
  const page = Promise.race([net, late]).then(r => r.status >= 500 || r.status === 429 ? caches.match(key).then(k => k || r) : r);
  e.respondWith(page.catch(() => caches.match(key).then(r => r || net)));
  if (e.waitUntil) e.waitUntil(net.catch(() => {}));  // (the worker stays up until the late answer is kept)
});
