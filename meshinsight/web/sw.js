/* Each installation has its own cache, including on hosted project subpaths. */
const root = new URL(self.registration.scope);
const prefix = `brumesh:${root.pathname}:`;
const cacheName = prefix + "v11";
// the pages (~1.5 MB each) are not precached: the fetch handler keeps the one actually opened
const shell = ["manifest.webmanifest", "manifest.nl.webmanifest", "manifest.en.webmanifest", "app-192.png", "app-512.png", "alerts.json"];
const asset = (path) => new URL(path, root).href;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(cacheName).then((cache) => cache.addAll(shell.map(asset))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((name) => name.startsWith(prefix) && name !== cacheName).map((name) => caches.delete(name)));
    await self.clients.claim();
    // the page that registered the worker loaded before it, so the fetch handler never saw it: keep it now
    const cache = await caches.open(cacheName);
    for (const client of await self.clients.matchAll({ type: "window" })) {
      const url = new URL(client.url), path = url.pathname.slice(root.pathname.length) || "index.html";
      if (url.pathname.startsWith(root.pathname) && ["index.html", "index.nl.html", "index.en.html"].includes(path)) {
        await cache.add(asset(path)).catch(() => {});
      }
    }
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request, url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== root.origin || !url.pathname.startsWith(root.pathname)) return;
  const path = url.pathname.slice(root.pathname.length);
  const page = request.mode === "navigate" && ["", "index.html", "index.nl.html", "index.en.html"].includes(path);
  // the map library (vendor/) is cached once fetched, so the map opens offline too; basemap tiles are not
  if (!page && !shell.includes(path) && !path.startsWith("vendor/") && !["dashboard.json", "report.json", "history.json", "packets.json"].includes(path)) return;
  const key = asset(path || "index.html");
  event.respondWith((async () => {
    const cache = await caches.open(cacheName);
    try {
      const response = await fetch(request);
      if (response.ok) await cache.put(key, response.clone());
      if (response.ok) return response;
      return (await cache.match(key)) || response;
    } catch (error) {
      return (await cache.match(key)) || Response.error();
    }
  })());
});

self.addEventListener("push", (event) => {
  event.waitUntil((async () => {
    const { body, tag, view, lang, title, node } = event.data?.json() || {};
    if (!body) return;
    await self.registration.showNotification(title || "BeMeshLink", {
      body, tag, icon: asset("app-192.png"), data: { view, lang, node },
    });
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const { lang, view, node } = event.notification.data || {};
  const page = ({ en: "index.en.html", nl: "index.nl.html" })[lang] || "index.html";
  const target = new URL(page, root);
  target.hash = node ? "node=" + encodeURIComponent(node) : ["repeaters", "regions"].includes(view) ? view : "overview";
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const existing = windows.find((client) => new URL(client.url).pathname === target.pathname);
    if (existing) {
      await existing.navigate(target.href);
      await existing.focus();
    } else {
      await self.clients.openWindow(target.href);
    }
  })());
});
