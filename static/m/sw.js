/* trimmed mobile view — minimal service worker.
   Only makes the shell installable and survives a dropped connection; data is
   never cached (it is live status). Requires a secure context — the public
   hostname (HTTPS) qualifies, plain LAN HTTP does not. */
const CACHE = "homelab-m-v2";
const SHELL = ["/m/", "/m/icon-192-v2.png", "/m/icon-512-v2.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((k) => Promise.all(k.filter((x) => x !== CACHE).map((x) => caches.delete(x)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (u.pathname.startsWith("/m/status") || u.pathname.startsWith("/m/") && !SHELL.includes(u.pathname)) return;
  if (e.request.method !== "GET") return;
  e.respondWith(fetch(e.request).then((r) => { const c = r.clone(); caches.open(CACHE).then((x) => x.put(e.request, c)).catch(() => {}); return r; })
    .catch(() => caches.match(e.request).then((hit) => hit || caches.match("/m/"))));
});
