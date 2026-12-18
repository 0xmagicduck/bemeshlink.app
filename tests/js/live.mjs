// Exercises the live dashboard against a fake EventSource.
import fs from "node:fs";

const [, , scriptPath, failuresPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };
const ids = ["live", "pk-live-filter", "pk-live-type", "pk-live-pause", "pk-live-status", "pk-live-last",
  "pk-live-rows", "pk-live-scroll", "pk-live-count"];
const hosts = Object.fromEntries(ids.map((id) => ["#" + id, { hidden: true, innerHTML: "", textContent: "", value: "" }]));
const $ = (s) => hosts[s] || null;
const esc = (s) => String(s);
const fmt = (v, d = 1) => Number(v).toFixed(d);
const tr = (s, ...v) => typeof s === "string" ? s : s.map((p, i) => p + (v[i] ?? "")).join("");
const searchKey = (s) => s.toLowerCase();
const PACKET_TYPE = { ADVERT: "Advert", TXT_MSG: "Direct message" };
const packetType = (type) => PACKET_TYPE[type] || type;
const clockDay = String, clockTime = String;
const heardFeed = () => {};
let D = { meta: { generated: 1000 }, nodes: [], edges: [], observers: [] };
const OBS = new Map([["obs1", { id: "obs1", name: "Moniteur" }]]);
const indexed = [];
const indexReport = () => indexed.push(D.meta.generated);
const calls = [];
const hero = () => calls.push("hero");
const kpis = () => calls.push("kpis");
const atlasRefresh = () => calls.push("atlas");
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
const window = { scrollY: 4242, scrollTo: (x, y) => scrolls.push([x, y]), setInterval() {} };
let fetches = 0, served = 2000, slimMissing = false;
const fetched = [];
const fetch = async (url) => {
  fetches += 1;
  fetched.push(url);
  ok(url === "dashboard.json" || url === "report.json", `unexpected fetch ${url}`);
  if (slimMissing && url === "dashboard.json") return { ok: false, status: 404 };
  return { ok: true, status: 200, json: async () => ({ meta: { generated: served }, nodes: [], edges: [], observers: [] }) };
};
class FakeEventSource {
  constructor(url) { this.url = url; this.handlers = {}; FakeEventSource.last = this; }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  emit(name, data) { this.handlers[name]({ data: JSON.stringify(data) }); }
  static CLOSED = 2;
}
const stubs = { $, esc, fmt, tr, searchKey, PACKET_TYPE, packetType, clockDay, clockTime, D, OBS,
  indexReport, hero, kpis, atlasRefresh, freshness, drawn, route, show, renderNode, PACKETS, packetsLoaded, HISTORY, heardFeed,
  window, fetch, EventSource: FakeEventSource };
const api = new Function(...Object.keys(stubs), fs.readFileSync(scriptPath, "utf8") +
  `; return { liveState, liveReport, liveFeed, get D() { return D; }, get PACKETS() { return PACKETS; },
    get packetsLoaded() { return packetsLoaded; }, get HISTORY() { return HISTORY; } };`)(...Object.values(stubs));

api.liveFeed();
const source = FakeEventSource.last;
ok(source?.url === "api/v1/live", "liveFeed opens api/v1/live");
const now = Date.now() / 1000;
const first = { id: 1, hash: "aa".repeat(32), ts: now - 1, observer: "obs1", type: "ADVERT", hops: 2, path: "12 ab", snr: -3.5, rssi: -90, source: "mqtt" };
const second = { id: 2, hash: "bb".repeat(32), ts: now, observer: "obs2", observer_name: "New monitor", type: "TXT_MSG", hops: 0 };
source.emit("hello", { generated: 1000, reset: true, packets: [first] });
ok(!$("#live").hidden && $("#live").textContent === "Live", "badge shows after a recent reception");
ok($("#pk-live-rows").innerHTML.includes("Moniteur"), "hello displays recent history immediately");
ok($("#pk-live-rows").innerHTML.includes("-90 dBm"), "RSSI is shown");
ok($("#pk-live-rows").innerHTML.includes("12 ab"), "the observed path is shown");
ok($("#pk-live-rows").innerHTML.includes("MQTT"), "the broker source is shown");
ok($("#pk-live-status").textContent === "Feed connected" && $("#pk-live-last").textContent === `· last reception ${now - 1}`,
  "the live region holds the state, the reception time sits beside it");

$("#pk-live-pause").onclick();
source.emit("packets", { packets: [first, second] });
ok(api.liveState.packets.length === 2, "replayed rows are deduplicated");
ok(!$("#pk-live-rows").innerHTML.includes("New monitor"), "pause freezes visible rows");
ok(seen.at(-1) === now, "freshness continues while paused");
$("#pk-live-pause").onclick();
ok($("#pk-live-rows").innerHTML.indexOf("bbbbbbbb") < $("#pk-live-rows").innerHTML.indexOf("aaaaaaaa"), "resume shows newest rows first");
$("#pk-live-filter").value = "12 ab";
$("#pk-live-filter").oninput();
ok(!$("#pk-live-rows").innerHTML.includes("New monitor"), "path filter hides nonmatching packets");
$("#pk-live-type").value = "TXT_MSG";
$("#pk-live-type").onchange();
ok($("#pk-live-scroll").hidden, "search and type filter combine");

source.readyState = 0;
source.emit("error", {});
ok($("#live").hidden && $("#pk-live-status").textContent.includes("reconnecting"), "temporary failures show reconnecting");
ok($("#pk-live-last").textContent === "", "the reception time goes with the connection");
source.readyState = FakeEventSource.CLOSED;
source.emit("error", {});
ok($("#pk-live-status").textContent === "Live feed unavailable", "terminal failures show unavailable");

await api.liveReport(1000);
ok(fetches === 0, "older or equal snapshots are not fetched");
await api.liveReport(2000);
ok(fetches === 1 && fetched[0] === "dashboard.json" && api.D.meta.generated === 2000 && indexed.length === 1,
  "new snapshot is swapped from the slim view and indexed");
ok(api.PACKETS === null && api.packetsLoaded === null && api.HISTORY === null, "lazy caches are cleared");
ok(calls.includes("hero") && calls.includes("kpis") && calls.includes("freshness"), "header summaries redraw");
ok(calls.includes("atlas"), "the atlas redraws its layers from the new report");
ok(JSON.stringify(shown) === JSON.stringify([["packets", {}]]), "route is preserved");
ok(JSON.stringify(nodePanels) === JSON.stringify(["pk1"]), "open panel is preserved");
ok(JSON.stringify(scrolls) === JSON.stringify([[0, 4242]]), "scroll is preserved");
ok(api.liveState.packets.length === 2, "snapshot updates preserve the live journal");
source.emit("hello", { generated: 2000, reset: true, packets: [{ ...first, hash: "cc".repeat(32) }] });
ok(api.liveState.packets.length === 1 && api.liveState.packets[0].hash.startsWith("cc"), "a replaced stream resets old IDs");
served = 3000;
slimMissing = true;
await api.liveReport(3000);
ok(JSON.stringify(fetched.slice(1)) === JSON.stringify(["dashboard.json", "report.json"]) && api.D.meta.generated === 3000,
  "without dashboard.json (older deploys) the full report is fetched");

if (failures.length) {
  fs.writeFileSync(failuresPath, failures.join("\n") + "\n");
  process.exit(1);
}
