/* UNIQUE AI service worker (Master Plan 2 v3, Phase 3 — web app/PWA).
   Chromebook-first PWA foundation: the app shell is cached so the
   dashboard opens offline; /api/* is network-first with an honest
   offline fallback (never a fake success). No secret ever lives in
   this file — it holds no token and no key. Bump CACHE_VERSION when
   the shell changes so old caches are dropped on activation. */
var CACHE_VERSION = "unique-ai-shell-v1";
var CACHE_NAME = CACHE_VERSION;
var APP_SHELL = [
  "/",
  "/app.js",
  "/styles.css",
  "/manifest.webmanifest",
  "/vendor/maplibre-gl.js",
  "/vendor/maplibre-gl.css",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(APP_SHELL);
    }).then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (key) {
        if (key !== CACHE_NAME) return caches.delete(key);
        return null;
      }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener("fetch", function (event) {
  var url = new URL(event.request.url);
  if (event.request.method !== "GET") return;
  if (url.origin !== self.location.origin) return; // tiles, geocoder: browser cache only

  if (url.pathname.indexOf("/api/") === 0 || url.pathname === "/health") {
    // API: network-first. Offline, answer with an honest JSON error
    // (503) so the UI can say "offline" instead of inventing data.
    event.respondWith(
      fetch(event.request).catch(function () {
        return new Response(JSON.stringify({
          detail: "Offline — the server is unreachable. Queued work will sync when you reconnect."
        }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        });
      })
    );
    return;
  }

  // App shell + static assets: cache-first, network updates the cache.
  event.respondWith(
    caches.match(event.request).then(function (cached) {
      var network = fetch(event.request).then(function (response) {
        if (response && response.ok) {
          var copy = response.clone();
          caches.open(CACHE_NAME).then(function (cache) { cache.put(event.request, copy); });
        }
        return response;
      }).catch(function () { return cached || null; });
      return cached || network;
    })
  );
});
