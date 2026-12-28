/* Each installation has its own cache, including on hosted project subpaths. */
const root = new URL(self.registration.scope);
const prefix = `brumesh:${root.pathname}:`;
const cacheName = prefix + "v14";
// the pages (~0.5 MB each) are not precached: the fetch handler keeps the one actually opened
const shell = ["manifest.webmanifest", "manifest.nl.webmanifest", "manifest.en.webmanifest", "app-192.png", "app-512.png", "alerts.json"];
const data = ["dashboard.v2.json", "dashboard.json", "report.json", "history.json", "packets.json"];
const asset = (path) => new URL(path, root).href;
// every address of a page (Caddy serves / , /nl and /en), and the one name its copy is kept under
const pages = { "": "index.html", "index.html": "index.html", nl: "index.nl.html", "index.nl.html": "index.nl.html",
  en: "index.en.html", "index.en.html": "index.en.html" };
const pathOf = (url) => (url.origin === root.origin && url.pathname.startsWith(root.pathname) ? url.pathname.slice(root.pathname.length) : null);
const pageOf = (url) => { const path = pathOf(url); return path !== null && Object.hasOwn(pages, path) ? pages[path] : null; };
// a file named by its content (render.py: _vendor): the name without its hash
const HASHED = /^vendor\/.+-1\.(?=[0-9a-f]{12}\.js$)/;
const PATIENCE_MS = 2500;   // a page the network has not begun to answer by then opens from its copy

/** Store an answer. A page comes after the scripts it names, so a copy can always start; a script then replaces the one
    before it, unless a page still kept names that one. */
async function keep(cache, path, response) {
  const html = Object.values(pages).includes(path) ? await response.clone().text() : "";
  const scripts = [...html.matchAll(/ src="(vendor\/[^"]+)"/g)].map((m) => m[1]);
  for (const script of scripts) {
    if (await cache.match(asset(script))) continue;
    const got = await fetch(asset(script), { cache: "force-cache" });
    if (!got.ok) return;
    await cache.put(asset(script), got);
  }
  await cache.put(asset(path), response);
  const now = [path, ...scripts].filter((name) => HASHED.test(name));
  if (!now.length) return;
  const stems = now.map((name) => asset(HASHED.exec(name)[0]));
  const old = (await cache.keys()).map(({ url }) => url).filter((url) => !now.some((name) => asset(name) === url) && stems.some((stem) => url.startsWith(stem)));
  if (!old.length) return;
  const kept = await Promise.all([...new Set(Object.values(pages))].map(async (page) => (await (await cache.match(asset(page)))?.clone().text()) || ""));
  for (const url of old) if (!kept.some((text) => text.includes(url.slice(root.href.length)))) await cache.delete(url);
}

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
        if (response.ok) await keep(cache, page, response);
      } catch { /* offline, or the storage is full: the next visit keeps it */ }
    }
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request, path = pathOf(new URL(request.url));
  if (request.method !== "GET" || path === null) return;
  const page = request.mode === "navigate" ? pageOf(new URL(request.url)) : null;
  // the map library (vendor/) is cached once fetched, so the map opens offline too; basemap tiles are not
  // nor are the film (megabytes for an ornament, and a player asks for parts, which a cache cannot store) and the office of
  // the support page (megabytes too, for a page that says nothing offline): the browser's own cache holds them
  if (!page && !shell.includes(path) && !path.startsWith("vendor/") && !data.includes(path) || path.endsWith(".mp4") || path.startsWith("vendor/office-")) return;
  const key = asset(page || path);
  const kept = async () => (await caches.open(cacheName)).match(key);
  if (HASHED.test(path)) {   // its content never changes under that name: the copy is the answer
    let done;
    event.waitUntil(new Promise((resolve) => { done = resolve; }));
    event.respondWith((async () => {
      try {
        const copy = await kept();
        if (copy) { done(); return copy; }
        const response = await fetch(request);
        if (!response.ok) { done(); return response; }
        const mine = response.clone();   // before the reader starts on the body
        caches.open(cacheName).then((cache) => keep(cache, path, mine)).catch(() => {}).then(done);
        return response;
      } catch { done(); return Response.error(); }
    })());
    return;
  }
  const network = fetch(request);
  // the copy is stored beside the answer: the reader gets the first bytes at once, and a full storage costs nothing
  event.waitUntil(network.then(async (response) => {
    if (!response.ok) return;
    const copy = response.clone(), cache = await caches.open(cacheName);
    await keep(cache, page || path, copy);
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
  const room = { admin: "admin#support", support: "support?lang=" + (lang || "fr") }[view];
  if (room) {   // the owner's inbox and the support page: an open one may hold a reply being written, so it stays as it is
    event.waitUntil((async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const open = windows.find((client) => pathOf(new URL(client.url)) === view);
      await (open ? open.focus() : self.clients.openWindow(asset(room)));
    })());
    return;
  }
  const page = ({ en: "index.en.html", nl: "index.nl.html" })[lang] || "index.html";
  const target = new URL(page, root);
  target.hash = node ? "node=" + encodeURIComponent(node) : ["repeaters", "regions"].includes(view) ? view : "overview";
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
