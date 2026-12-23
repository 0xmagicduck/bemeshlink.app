// Exercises the live feed logic (frontend/src/lib/logic/live.js) against a fake EventSource, run by
// tests/test_live.py: replayed receptions are deduplicated and kept newest first, the state follows
// the stream, a newer analysis is fetched (slim view first) and handed over once, older ones never.
import fs from "node:fs";
import { pathToFileURL } from "node:url";

const [, , scriptPath, failuresPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };
const live = await import(pathToFileURL(scriptPath).href);

class FakeEventSource {
  constructor(url) { this.url = url; this.handlers = {}; FakeEventSource.last = this; }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  emit(name, data) { this.handlers[name]({ data: JSON.stringify(data) }); }
  close() { this.closed = true; }
  static CLOSED = 2;
}
let generated = 1000, served = 2000, slimMissing = false;
const fetched = [], swapped = [], batches = [], changes = [];
const fetch = async (url) => {
  fetched.push(url);
  ok(["dashboard.v2.json", "dashboard.json", "report.json"].includes(url), `unexpected fetch ${url}`);
  if (slimMissing && url !== "report.json") return { ok: false, status: 404 };
  if (url === "dashboard.v2.json") return { ok: true, status: 200, json: async () => ({ "~": [], view: { meta: { generated: served }, nodes: [], edges: [], observers: [] } }) };
  return { ok: true, status: 200, json: async () => ({ meta: { generated: served }, nodes: [], edges: [], observers: [] }) };
};
const feed = live.connectLive({ EventSource: FakeEventSource, fetch, generated: () => generated,
  onChange: (s) => changes.push(s.status), onPackets: (b) => batches.push(b),
  onReport: (next) => { swapped.push(next.meta.generated); generated = next.meta.generated; } });
const source = FakeEventSource.last;
ok(source?.url === "api/v1/live", "the feed opens api/v1/live");
ok(feed.get().status === "connecting" && live.liveLabel(feed.get()) === "connecting", "it starts connecting");

const now = Date.now() / 1000;
const first = { id: 1, hash: "aa".repeat(32), ts: now - 1, observer: "obs1", type: "ADVERT", hops: 2, path: "12 ab", snr: -3.5, rssi: -90, source: "mqtt" };
const second = { id: 2, hash: "bb".repeat(32), ts: now, observer: "obs2", observer_name: "New monitor", type: "TXT_MSG", hops: 0 };
source.emit("hello", { generated: 1000, reset: true, packets: [first] });
ok(feed.get().status === "online" && feed.get().packets.length === 1, "hello brings the recent history");
ok(live.liveLabel(feed.get()) === "connected" && feed.get().latest === now - 1, "the state says connected, with the last reception");
ok(live.liveBadge(feed.get(), now) && !live.liveBadge(feed.get(), now + 200), "the badge shows only after a recent reception");
source.emit("packets", { packets: [first, second, { id: 3 }, null] });
ok(feed.get().packets.length === 2, `replayed rows are deduplicated and broken ones skipped, got ${feed.get().packets.length}`);
ok(feed.get().packets[0].id === 2, "newest first");
ok(batches.length === 2 && batches[1].length === 4, "each batch reaches the page (« Am I heard? »)");
const byName = (p) => p.observer_name || p.observer;
const key = (s) => s.toLowerCase();
ok(feed.get().packets.filter((p) => live.liveMatches(p, "", "12 ab", byName, key)).length === 1, "the path filter keeps the matching packet");
ok(feed.get().packets.filter((p) => live.liveMatches(p, "TXT_MSG", "12 ab", byName, key)).length === 0, "search and type filter combine");
ok(feed.get().packets.filter((p) => live.liveMatches(p, "", "new monitor", byName, key)).length === 1, "the observer's name is searched");
ok(live.mergeLive([], Array.from({ length: 200 }, (_, i) => ({ id: i, ts: i }))).packets.length === live.LIVE_LIMIT, "the journal is capped");

source.readyState = 0;
source.emit("error", {});
ok(feed.get().status === "retrying" && !live.liveBadge(feed.get(), now), "temporary failures show reconnecting, without the badge");

await feed.report(1000);
ok(fetched.length === 0, "older or equal snapshots are not fetched");
await feed.report(2000);
ok(fetched[0] === "dashboard.v2.json" && JSON.stringify(swapped) === "[2000]", "a newer snapshot is fetched from the slim view and handed over");
ok(feed.get().packets.length === 2, "a snapshot swap keeps the live journal");
source.emit("hello", { generated: 2000, reset: true, packets: [{ ...first, hash: "cc".repeat(32) }] });
ok(feed.get().packets.length === 1 && feed.get().packets[0].hash.startsWith("cc"), "a replaced stream resets old IDs");
served = 3000;
slimMissing = true;
await feed.report(3000);
ok(JSON.stringify(fetched.slice(1)) === JSON.stringify(["dashboard.v2.json", "dashboard.json", "report.json"]) && generated === 3000,
  "without dashboard.json (older deploys) the full report is fetched");
// two announcements during one swap: the later one is fetched once the first is done
served = 5000;
slimMissing = false;
const a = feed.report(4000), b = feed.report(5000);
await a; await b;
await new Promise((resolve) => setTimeout(resolve, 0));
ok(swapped.at(-1) === 5000 && swapped.filter((g) => g === 5000).length === 1, `a report announced mid-swap is fetched after it, got ${swapped}`);

// a refused stream (a deploy's 502) is final for the browser: the feed opens it again, further and further apart
{
  const timers = [];
  let wake = null, hidden = false, asked = 0, broken = false, held = 1000;
  const swaps = [];
  const f = live.connectLive({ EventSource: FakeEventSource, generated: () => held, hidden: () => hidden,
    onWake: (fn) => { wake = fn; return () => { wake = null; }; },
    setTimeout: (fn, ms) => { const t = { fn, ms }; timers.push(t); return t; },
    clearTimeout: (t) => { const i = timers.indexOf(t); if (i >= 0) timers.splice(i, 1); },
    fetch: async () => { asked++; if (broken) throw new TypeError("offline"); return { ok: true, status: 200, json: async () => ({ meta: { generated: 9000 } }) }; },
    onReport: (next) => { held = next.meta.generated; swaps.push(held); } });
  const refuse = () => { const s = FakeEventSource.last; s.readyState = FakeEventSource.CLOSED; s.emit("error", {}); };
  const fire = async () => { const t = timers.shift(); await t.fn(); };
  const waits = [], labels = [];
  for (let i = 0; i < 8; i++) {
    refuse();
    ok(timers.length === 1, "one attempt waits at a time");
    waits.push(timers[0].ms); labels.push(live.liveLabel(f.get()));
    await fire();
  }
  ok(waits[0] >= 4000 && waits[0] <= 6000 && waits[1] > waits[0] && waits[7] <= 360000 && waits[7] >= 240000, `5 s doubling to 5 min, got ${waits}`);
  ok(labels[0] === "retrying" && labels[7] === "unavailable", "a long outage is called one, while attempts go on");
  FakeEventSource.last.emit("hello", { generated: 1000, reset: true, packets: [] });
  ok(f.get().status === "online", "the feed is back");
  refuse();
  ok(timers[0].ms <= 6000, "a good connection resets the wait");
  const before = FakeEventSource.last;
  wake();
  ok(FakeEventSource.last !== before && timers.length === 0, "the network's return, or the reader's, opens it at once");
  before.emit("hello", { generated: 99999, reset: true, packets: [first] });
  ok(f.get().packets.length === 0, "a closed stream is no longer listened to");

  // a hidden tab downloads nothing until it is looked at, then only the latest report
  hidden = true;
  await f.report(8000);
  await f.report(9000);
  ok(asked === 0, "a hidden page does not download reports");
  hidden = false;
  broken = true;
  wake();
  await new Promise((r) => setTimeout(r, 0));
  ok(asked === 1 && timers.length === 1, "a failed download is tried again later");
  await fire(); await fire();
  ok(asked === 3 && timers.length === 0, `twice, then it waits for the next occasion, got ${asked}`);
  broken = false;
  wake();
  await new Promise((r) => setTimeout(r, 0));
  ok(asked === 4 && JSON.stringify(swaps) === "[9000]", "the return to the page fetches it");
  refuse();
  f.close();
  ok(timers.length === 0 && wake === null, "closing leaves no timer nor listener");
}

const noFeed = live.connectLive({ EventSource: undefined, fetch, generated: () => 0 });
ok(noFeed.get().status === "unavailable", "without EventSource the feed says it is unavailable");

// freshness: how old the snapshot is
ok(live.freshness(now - 600, 5, now).kind === "current", "ten minutes old is current");
ok(live.freshness(now - 3600, 5, now).kind === "awaiting", "an hour old awaits new data");
const late = live.freshness(now - 3 * 3600, 5, now);
ok(late.kind === "delayed" && late.stale && Math.round(late.hours) === 3, "three hours old is delayed, with the banner");
ok(live.freshness(null, 0, now).kind === "none" && live.freshness(null, 0, now).stale, "no reception at all says so");
ok(live.lastReception({ last_reception: null, generated: 9, counts: { observations: 2 } }) === 9, "a window with observations falls back to its generation");
ok(live.lastReception({ generated: 9, counts: { observations: 0 } }) === null, "an empty window has no last reception");

if (failures.length) {
  fs.writeFileSync(failuresPath, failures.join("\n") + "\n");
  process.exit(1);
}
