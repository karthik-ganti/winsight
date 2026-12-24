/* Service worker: caches the app shell so the dashboard opens instantly and works
   as an installed app; API calls always go to the network. */
const CACHE = "winsight-v13";
const SHELL = ["/", "/static/ui.js", "/static/app.js", "/static/style.css", "/static/icon.svg", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  // "reload": straight from the server, never an old copy from the browser's own cache
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: "reload" }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  // Other sites (Google's sign-in script) are not cached. API calls and downloads (the agent
  // installer is about 120 MB) always go straight to the network.
  if (e.request.method !== "GET" || url.origin !== self.location.origin
      || url.pathname.startsWith("/api/") || url.pathname.startsWith("/download/")) return;
  // Network first, always asking the server for a newer copy ("no-cache"); the cache is the
  // offline fallback. This keeps the shell fresh after updates.
  e.respondWith(fetch(e.request, { cache: "no-cache" }).then((res) => {
    const copy = res.clone();
    caches.open(CACHE).then((c) => c.put(e.request, copy));
    return res;
  }).catch(() => caches.match(e.request)));
});

// Web Push from the server (alerts arrive even when the app is closed).
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data?.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || "WinSight alert", {
    body: d.body || "", tag: d.tag, icon: "/static/icon.svg", badge: "/static/icon.svg",
    data: { url: d.url || "/" }, renotify: !!d.tag,
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = e.notification.data?.url || "/";
  e.waitUntil(self.clients.matchAll({ type: "window" }).then((list) => {
    for (const c of list) if ("focus" in c) { c.navigate(url); return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
