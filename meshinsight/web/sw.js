/* Each installation has its own cache, including on hosted project subpaths. */
const root = new URL(self.registration.scope);
const prefix = `brumesh:${root.pathname}:`;
const cacheName = prefix + "v13";
// the pages (~0.5 MB each) are not precached: the fetch handler keeps the one actually opened
const shell = ["manifest.webmanifest", "manifest.nl.webmanifest", "manifest.en.webmanifest", "app-192.png", "app-512.png", "alerts.json"];
const data = ["dashboard.v2.json", "dashboard.json", "report.json", "history.json", "packets.json"];
const asset = (path) => new URL(path, root).href;
// every address of a page (Caddy serves / , /nl and /en), and the one name its copy is kept under
const pages = { "": "index.html", "index.html": "index.html", nl: "index.nl.html", "index.nl.html": "index.nl.html",
  en: "index.en.html", "index.en.html": "index.en.html" };
const pathOf = (url) => (url.origin === root.origin && url.pathname.startsWith(root.pathname) ? url.pathname.slice(root.pathname.length) : null);
const pageOf = (url) => { const path = pathOf(url); return path !== null && Object.hasOwn(pages, path) ? pages[path] : null; };
const PATIENCE_MS = 2500;   // a page the network has not begun to answer by then opens from its copy

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(cacheName).then((cache) => cache.addAll(shell.map(asset))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((name) => name.startsWith(prefix) && name !== cacheName).map((name) => caches.delete(name)));
    await self.clients.claim();
    // the page that registered the worker loaded before it, so the fetch handler never saw it: keep it now,
    // from the browser's own cache at the address it was opened with, or a first visit downloads it twice
    const cache = await caches.open(cacheName);
    for (const client of await self.clients.matchAll({ type: "window" })) {
      const url = new URL(client.url), page = pageOf(url);
      url.hash = "";
      if (!page) continue;
      try {
        const response = await fetch(url.href, { cache: "force-cache" });
        if (!response.ok) continue;
        const html = await response.clone().text();
        await cache.put(asset(page), response);
        for (const [, path] of html.matchAll(/ src="(vendor\/[^"]+)"/g)) {
          const script = await fetch(asset(path), { cache: "force-cache" });
          if (script.ok) await cache.put(asset(path), script);
        }
      } catch { /* offline, or the storage is full: the next visit keeps it */ }
    }
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request, path = pathOf(new URL(request.url));
  if (request.method !== "GET" || path === null) return;
  const page = request.mode === "navigate" ? pageOf(new URL(request.url)) : null;
  // the map library (vendor/) is cached once fetched, so the map opens offline too; basemap tiles are not
  if (!page && !shell.includes(path) && !path.startsWith("vendor/") && !data.includes(path)) return;
  const key = asset(page || path);
  const network = fetch(request);
  const kept = async () => (await caches.open(cacheName)).match(key);
  // the copy is stored beside the answer: the reader gets the first bytes at once, and a full storage costs nothing
  event.waitUntil(network.then(async (response) => {
    if (!response.ok) return;
    const copy = response.clone(), cache = await caches.open(cacheName);
    await cache.put(key, copy);
    // a file named by its content (render.py: _vendor) takes the place of the one before it
    const stem = /^vendor\/.+-1\.(?=[0-9a-f]{12}\.js$)/.exec(path)?.[0];
    if (stem) for (const { url } of await cache.keys()) if (url !== key && url.startsWith(asset(stem))) await cache.delete(url);
  }).catch(() => {}));
  event.respondWith((async () => {
    try {
      const response = await (page ? Promise.race([network,
        new Promise((resolve) => setTimeout(resolve, PATIENCE_MS)).then(async () => (await kept()) || network)]) : network);
      return response.status >= 500 ? (await kept()) || response : response;   // the server is restarting
    } catch {
      return (await kept()) || Response.error();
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
  if (view === "admin") {   // the owner's inbox (support-admin.js): an open one may hold a reply being written, so it stays as it is
    event.waitUntil((async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const room = windows.find((client) => pathOf(new URL(client.url)) === "admin");
      await (room ? room.focus() : self.clients.openWindow(asset("admin#support")));
    })());
    return;
  }
  const page = ({ en: "index.en.html", nl: "index.nl.html" })[lang] || "index.html";
  const target = new URL(page, root);
  target.hash = node ? "node=" + encodeURIComponent(node) : ["repeaters", "regions", "support"].includes(view) ? view : "overview";
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const existing = windows.find((client) => pageOf(new URL(client.url)) === page);
    if (existing) {
      const url = new URL(existing.url);   // at its own address (/, /nl), so only the view changes
      url.hash = target.hash;
      await existing.navigate(url.href);
      await existing.focus();
    } else {
      await self.clients.openWindow(target.href);
    }
  })());
});
