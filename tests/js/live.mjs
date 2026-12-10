// Regression test for meshinsight/web/js/87-live.js, run by tests/test_live.py:
// a fake EventSource feeds packets and snapshot notices; the dashboard code must
// show the packets, update freshness, and swap a newer report in place (no reload).
import fs from "node:fs";

const [, , scriptPath, failuresPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };

const hosts = {
  "#pk-live": { hidden: true, innerHTML: "" },
  "#live": { hidden: true, innerHTML: "", textContent: "" },
};
const $ = (s) => hosts[s] || null;
const esc = (s) => String(s);
const fmt = (v, d = 1) => Number(v).toFixed(d);
const tr = (s, ...v) => (typeof s === "string" ? s : s.map((p, i) => p + (i < v.length ? v[i] : "")).join(""));
const locale = "en-GB";
let D = { meta: { generated: 1000 }, nodes: [], edges: [], observers: [] };
const OBS = new Map([["obs1", { id: "obs1", name: "Moniteur" }]]);
const indexed = [];
const indexReport = () => indexed.push(D.meta.generated);
const calls = [];
const hero = () => calls.push("hero");
const kpis = () => calls.push("kpis");
const seen = [];
const freshness = () => calls.push("freshness");
freshness.seen = (ts) => seen.push(ts);
const drawn = { overview: "stale", packets: "stale" };
const route = { view: "packets", params: {}, node: "pk1" };
const shown = [];
const show = (view, params) => shown.push([view, params]);
const nodePanels = [];
const renderNode = (pk) => nodePanels.push(pk);
let PACKETS = { packets: [] }, packetsLoaded = { x: 1 }, HISTORY = { y: 2 };
const scrolls = [];
const window = { scrollY: 4242, scrollTo: (x, y) => scrolls.push([x, y]) };
let fetches = 0;
const newReport = { meta: { generated: 2000 }, nodes: [], edges: [], observers: [{ id: "obs1", name: "Moniteur" }] };
const fetch = async (url) => {
  fetches += 1;
  ok(url === "report.json", `unexpected fetch ${url}`);
  return { ok: true, json: async () => newReport };
};
class FakeEventSource {
  constructor(url) { this.url = url; this.handlers = {}; FakeEventSource.last = this; }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  emit(name, data) { this.handlers[name]({ data: JSON.stringify(data) }); }
}
const stubs = { $, esc, fmt, tr, locale, D, OBS, indexReport, hero, kpis, freshness, drawn, route, show,
  renderNode, PACKETS, packetsLoaded, HISTORY, window, fetch, EventSource: FakeEventSource };
const api = new Function(...Object.keys(stubs), fs.readFileSync(scriptPath, "utf8") +
  `; return { liveState, livePackets, liveListHtml, liveReport, liveFeed,
    get D() { return D; }, get PACKETS() { return PACKETS; },
    get packetsLoaded() { return packetsLoaded; }, get HISTORY() { return HISTORY; } };`)(...Object.values(stubs));

const h1 = "aa".repeat(32), h2 = "bb".repeat(32);
api.liveFeed();
const source = FakeEventSource.last;
ok(source && source.url === "api/v1/live", "liveFeed opens api/v1/live");
source.emit("open", {});
ok(!hosts["#live"].hidden && hosts["#live"].textContent === "Live", "badge shows Live on open");

source.emit("packets", { packets: [
  { id: 1, hash: h1, ts: 1500, observer: "obs1", type: "ADVERT", hops: 2, snr: -3.5, rssi: -90 },
  { id: 2, hash: h2, ts: 1600, observer: "obs1", type: "TXT_MSG", hops: 0, snr: null, rssi: null },
] });
ok(api.liveState.total === 2, "packet total counts the batch");
ok(JSON.stringify(seen) === "[1500,1600]", `freshness saw both timestamps, got ${seen}`);
const html = hosts["#pk-live"].innerHTML;
ok(!hosts["#pk-live"].hidden, "live packet list is shown");
ok(html.includes("Moniteur"), "live list names the observer");
ok(html.includes("bbbbbbbb") && html.indexOf("bbbbbbbb") < html.indexOf("aaaaaaaa"), "live list is newest first");
ok(html.includes("2 packets received since this analysis."), "live list counts packets since the analysis");
api.livePackets([]);
api.livePackets(null);
ok(api.liveState.total === 2, "empty batches are ignored");

source.emit("error", {});
ok(hosts["#live"].hidden, "badge hides after an error");

await api.liveReport(900);
await api.liveReport(1000);
ok(fetches === 0, "older or equal snapshots are not fetched");
await api.liveReport(2000);
ok(fetches === 1, "a newer snapshot is fetched once");
ok(api.D.meta.generated === 2000, "the snapshot is swapped in place");
ok(indexed.length === 1, "the new snapshot is indexed (indexReport runs once)");
ok(api.PACKETS === null && api.packetsLoaded === null && api.HISTORY === null, "lazy caches are dropped on swap");
ok(calls.includes("hero") && calls.includes("kpis") && calls.includes("freshness"), "header summaries redraw on swap");
ok(JSON.stringify(shown) === JSON.stringify([["packets", {}]]), "the current view is redrawn with its route params");
ok(JSON.stringify(nodePanels) === JSON.stringify(["pk1"]), "the open repeater panel is redrawn");
ok(JSON.stringify(scrolls) === JSON.stringify([[0, 4242]]), "scroll is preserved across the swap");
ok(api.liveState.total === 0 && api.liveState.packets.length === 0, "live buffer clears once its packets are analysed");
ok(hosts["#pk-live"].hidden, "live list hides after the swap");

source.emit("report", { generated: 2000 });
ok(fetches === 1, "a repeated notice for the same snapshot does not refetch");
source.emit("hello", { generated: 3000 });
ok(fetches === 2 && api.D.meta.generated === 2000, "a fetched snapshot that is not newer is not swapped in");

if (failures.length) {
  fs.writeFileSync(failuresPath, failures.join("\n") + "\n");
  process.exit(1);
}
