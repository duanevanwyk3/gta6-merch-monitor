// Makes the monitor installable and lets it open offline (shows the last results it saw).
const CACHE = "vi-drops-v1";
const SHELL = ["./", "index.html", "manifest.json", "icon.svg"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;            // product images etc. go straight to the network
  e.respondWith(
    fetch(e.request).then(r => {                          // network first, so stock is always fresh
      const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request.url.split("?")[0], copy)); return r;
    }).catch(() => caches.match(e.request.url.split("?")[0]))
  );
});
