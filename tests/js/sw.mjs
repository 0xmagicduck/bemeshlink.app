// The service worker (meshinsight/web/sw.js) against fake caches, network and tabs, run by tests/test_sw.py.
import fs from "node:fs";
import vm from "node:vm";

const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };
const tick = () => new Promise((r) => setTimeout(r, 0));
const answer = (body, status = 200) => ({ status, ok: status < 300, body, clone() { return { ...this }; }, text: async () => String(body) });

function worker() {
  const W = { handlers: {}, timers: [], requests: [], store: new Map(), tabs: [], opened: [], put: null, network: null };
  const cache = {
    match: async (key) => W.store.get(key),
    keys: async () => [...W.store.keys()].map((url) => ({ url })),
    delete: async (key) => W.store.delete(key),
    put: async (key, response) => { await W.put?.(); W.store.set(key, response); },
    addAll: async () => {},
  };
  const self = { registration: { scope: "https://mesh.test/", showNotification() {} }, skipWaiting() {},
    addEventListener: (name, fn) => { W.handlers[name] = fn; },
    clients: { claim: async () => {}, matchAll: async () => W.tabs, openWindow: async (url) => { W.opened.push(url); } } };
  const fetch = (request, init) => { const url = request.url || request; W.requests.push([url, init?.cache]); return W.network(url); };
  vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), { self, fetch, URL, Response: { error: () => answer("error", 0) },
    caches: { open: async () => cache, keys: async () => [], delete: async () => {} }, setTimeout: (fn, ms) => { W.timers.push({ fn, ms }); } });
  W.event = (name, event) => { const waits = []; W.handlers[name]({ waitUntil: (p) => waits.push(p), ...event }); return () => Promise.all(waits); };
  W.get = (path, mode = "navigate") => {
    let reply;
    const settled = W.event("fetch", { request: { url: "https://mesh.test/" + path, method: "GET", mode }, respondWith: (p) => { reply = p; } });
    return { reply, settled };
  };
  return W;
}
const at = (path) => "https://mesh.test/" + path;

{ // the answer reaches the browser before its copy is stored, and a full storage costs nothing
  const W = worker();
  let store;
  W.put = () => new Promise((_, no) => { store = no; });
  W.network = async () => answer("new");
  const { reply, settled } = W.get("");
  ok((await reply).body === "new", "the page is answered while its copy is still being stored");
  await tick();
  store(new Error("QuotaExceededError"));
  await settled();
  ok(W.store.size === 0, "a storage that refuses is ignored");
}
{ // every address of a page has the same copy
  const W = worker();
  W.network = async (url) => answer(url);
  for (const path of ["", "nl", "en"]) await W.get(path).settled();
  ok(JSON.stringify([...W.store.keys()]) === JSON.stringify(["index.html", "index.nl.html", "index.en.html"].map(at)), `kept under one name each, got ${[...W.store.keys()]}`);
  W.network = async () => { throw new TypeError("offline"); };
  ok((await W.get("index.nl.html").reply).body === at("nl"), "/nl opens offline under its other name");
  ok((await W.get("nl").reply).body === at("nl"), "/nl opens offline");
  ok(W.get("privacy.html").reply === undefined, "other pages are left to the browser");
}
{ // a file named by its content takes the place of the one before it, and no other
  const W = worker(), name = (stem, n) => `vendor/${stem}-1.${String(n).repeat(12)}.js`;
  W.network = async (url) => answer(url);
  for (const path of [name("app-fr", 1), name("app-nl", 1), "vendor/pmtiles-4.5.0.js", name("app-fr", 2)]) await W.get(path, "no-cors").settled();
  ok(JSON.stringify([...W.store.keys()]) === JSON.stringify([name("app-nl", 1), "vendor/pmtiles-4.5.0.js", name("app-fr", 2)].map(at)), `one file per name, got ${[...W.store.keys()]}`);
}
{ // the copy of such a file is the answer, and the network is not asked
  const W = worker(), app = "vendor/app-fr-1.111111111111.js";
  W.network = async (url) => answer(url);
  await W.get(app, "no-cors").settled();
  W.network = async () => { throw new TypeError("offline"); };
  ok((await W.get(app, "no-cors").reply).body === at(app) && W.requests.length === 1, "asked once");
}
{ // a kept page always has its script: the new one is stored first, the old one leaves with the page that named it
  const W = worker(), app = (n) => `vendor/app-fr-1.${String(n).repeat(12)}.js`, page = (n) => `<script src="${app(n)}"></script>`;
  let n = 1, scripts = true;
  W.network = async (url) => { if (!url.includes("vendor/")) return answer(page(n)); if (!scripts) throw new TypeError("offline"); return answer(url); };
  await W.get("").settled();
  ok(W.store.has(at(app(1))), "stored with the page");
  n = 2; scripts = false;
  await W.get("").settled();
  ok(W.store.get(at("index.html")).body === page(1) && W.store.has(at(app(1))), "without its script the new page does not replace the old copy");
  scripts = true;
  await W.get(app(2), "no-cors").settled();
  ok(W.store.has(at(app(1))), "the old script stays while the kept page names it");
  await W.get("").settled();
  ok(W.store.get(at("index.html")).body === page(2) && W.store.has(at(app(2))) && !W.store.has(at(app(1))), "then both are replaced");
}
{ // the 3D engine is named in the page's data, not in a src: kept once the map was raised, dropped when no kept page names it
  const W = worker(), engine = (n) => `vendor/depth-1.${String(n).repeat(12)}.js`, page = (n) => `<html data-map-assets="{&quot;depth&quot;: &quot;${engine(n)}&quot;}">`;
  let n = 1;
  W.network = async (url) => answer(url.includes("vendor/") ? url : page(n));
  await W.get("").settled();
  await W.get("nl").settled();
  ok(!W.store.has(at(engine(1))), "not fetched with the page");
  await W.get(engine(1), "no-cors").settled();
  n = 2;
  await W.get("").settled();
  await W.get(engine(2), "no-cors").settled();
  ok(W.store.has(at(engine(1))) && W.store.has(at(engine(2))), "/nl, kept from before, still names the old one");
  await W.get("nl").settled();
  n = 3;
  await W.get("").settled();
  await W.get(engine(3), "no-cors").settled();
  ok(!W.store.has(at(engine(1))) && W.store.has(at(engine(2))) && W.store.has(at(engine(3))), `the one no page names is gone, got ${[...W.store.keys()]}`);
}
{ // the film goes straight to the network, its poster is kept
  const W = worker();
  W.network = async (url) => answer(url);
  ok(W.get("vendor/message-journey-1.mp4", "no-cors").reply === undefined && !W.requests.length, "the worker leaves the film to the browser");
  for (const file of ["office-room-1.bin", "office-still-day-1.webp", "office-1.111111111111.js"])
    ok(W.get("vendor/" + file, "no-cors").reply === undefined && !W.requests.length, `the worker leaves the support page's office to the browser: ${file}`);
  await W.get("vendor/message-journey-1.webp", "no-cors").settled();
  ok(W.store.has(at("vendor/message-journey-1.webp")), "the poster is kept");
}
{ // a slow network: the copy after 2.5 s, the answer when it comes for the next visit
  const W = worker();
  W.store.set(at("index.html"), answer("old"));
  let arrive;
  W.network = () => new Promise((r) => { arrive = r; });
  const { reply, settled } = W.get("");
  ok(W.timers[0].ms === 2500, "the network has 2.5 s to begin");
  W.timers[0].fn();
  ok((await reply).body === "old", "then the copy opens");
  arrive(answer("new"));
  await settled();
  ok(W.store.get(at("index.html")).body === "new", "the late answer is kept");
  // without a copy it waits
  const E = worker();
  let come;
  E.network = () => new Promise((r) => { come = r; });
  const slow = E.get("");
  E.timers[0].fn();
  await tick();
  come(answer("late"));
  ok((await slow.reply).body === "late", "with no copy the network is waited for");
}
{ // a restarting server falls back on the copy; a missing file does not
  const W = worker();
  for (const name of ["index.html", "dashboard.v2.json"]) W.store.set(at(name), answer("old"));
  W.network = async () => answer("bad gateway", 502);
  ok((await W.get("").reply).body === "old", "502: the copy");
  W.network = async () => answer("gone", 404);
  ok((await W.get("dashboard.v2.json", "cors").reply).status === 404, "404 is told to the page, which then asks for the older form");
}
{ // the first visit keeps the page it already downloaded, at the address it was opened with
  const W = worker();
  W.network = async (url) => answer(url);
  W.tabs = [{ url: at("nl#repeaters") }, { url: at("privacy.html") }];
  await W.event("activate", {})();
  ok(JSON.stringify(W.requests) === JSON.stringify([[at("nl"), "force-cache"]]), `one read, from the browser's cache, got ${JSON.stringify(W.requests)}`);
  ok(W.store.has(at("index.nl.html")), "kept under the page's name");
}
{ // an alert reuses the tab already open, whatever its address
  const W = worker(), went = [];
  W.tabs = [{ url: at("privacy.html") }, { url: at("nl"), navigate: async (url) => { went.push(url); }, focus: async () => {} }];
  await W.event("notificationclick", { notification: { close() {}, data: { lang: "nl", node: "ab12" } } })();
  ok(went[0] === at("nl#node=ab12") && !W.opened.length, `the open tab shows it, got ${went}`);
  await W.event("notificationclick", { notification: { close() {}, data: { lang: "en", view: "regions" } } })();
  ok(W.opened[0] === at("index.en.html#regions"), "no tab in that language: a new one");
}
{ // an answer opens the support page, a new request the owner's inbox; neither reloads one already open
  const W = worker();
  const click = (view, lang = "fr") => W.event("notificationclick", { notification: { close() {}, data: { lang, view } } })();
  await click("support", "nl");
  await click("admin");
  ok(JSON.stringify(W.opened) === JSON.stringify([at("support?lang=nl"), at("admin#support")]), `opened ${W.opened}`);
  let focused = 0;
  const tab = (path) => ({ url: at(path), navigate: async () => { throw new Error("a reply being written is lost"); }, focus: async () => { focused += 1; } });
  W.tabs = [{ url: at("") }, tab("admin"), tab("support?lang=fr#request-1")];
  await click("admin");
  await click("support");
  ok(focused === 2 && W.opened.length === 2, "the open one comes to the front");
}

if (failures.length) { console.error(failures.map((f) => "FAIL " + f).join("\n")); process.exit(1); }
