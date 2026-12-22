// Regression test for the watch logic of frontend/src/lib/logic/pwa.js, run by
// tests/test_watch.py: a watched repeater that just went down is reported once,
// from the fresh poll first and from the snapshot when the poll does not know it,
// and reported back up once when it recovers.
import fs from "node:fs";
import { pathToFileURL } from "node:url";

const [, , scriptPath, failuresPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };

const { watchTransitions, meshNotices } = await import(pathToFileURL(scriptPath).href);

const nodes = new Map([
  ["aa", { status: "up" }],
  ["bb", { status: "down" }],
  ["cc", { status: "likely-down" }],
]);
let r = watchTransitions(["aa", "bb"], [], { aa: ["down", 3], bb: ["up", 0.1] }, nodes);
ok(JSON.stringify(r.down) === '["aa"]', `fresh poll states win over the snapshot, got ${JSON.stringify(r.down)}`);
ok(JSON.stringify(r.fresh) === '["aa"]', `a newly down repeater is reported, got ${JSON.stringify(r.fresh)}`);
r = watchTransitions(["aa", "bb"], ["aa"], { aa: ["down", 3] }, nodes);
ok(JSON.stringify(r.fresh) === '["bb"]', "an already seen outage is not reported again");
ok(JSON.stringify(r.down) === '["aa","bb"]', "it stays listed while it is down");
r = watchTransitions(["bb", "cc", "zz"], ["aa"], {}, nodes);
ok(JSON.stringify(r.down) === '["bb","cc"]', `unknown keys fall back to the snapshot, got ${JSON.stringify(r.down)}`);
ok(JSON.stringify(r.fresh) === '["bb","cc"]', "down and likely-down both report, missing nodes are skipped");
r = watchTransitions([], ["aa"], { aa: ["down", 3] }, nodes);
ok(r.down.length === 0 && r.fresh.length === 0, "nothing watched, nothing reported");
// recovery: an outage seen earlier reports once when the repeater is up again, and stays
// seen while it is only uncertain or missing from the data
r = watchTransitions(["aa", "bb", "cc", "zz"], ["aa", "bb", "zz"], { aa: ["up", 0.1], bb: ["uncertain", 2] }, nodes);
ok(JSON.stringify(r.back) === '["aa"]', `a seen outage that is up again is reported back, got ${JSON.stringify(r.back)}`);
ok(JSON.stringify(r.seen) === '["bb","cc","zz"]', `uncertain and missing outages stay seen, got ${JSON.stringify(r.seen)}`);
r = watchTransitions(["aa"], [], { aa: ["up", 0.1] }, nodes);
ok(r.back.length === 0 && r.seen.length === 0, "a repeater that was never down is not reported back");

// mesh alerts: one notice per outage, none for a watched repeater, and an outage that left the alerts
// (declared over a day ago) stays seen until the repeater is up again
const alerts = [{ id: "down:aa", pk: "aa" }, { id: "down:bb", pk: "bb" }, { id: "low-score" }];
r = meshNotices(alerts, ["low-score", "down:cc", "down:dd", "down:zz", "area:BRU"], ["bb"],
  { aa: ["down", 3], bb: ["down", 4], cc: ["uncertain", 30], dd: ["up", 0.1] });
ok(JSON.stringify(r.fresh.map((a) => a.id)) === '["down:aa"]', `only the new, unwatched outage is told, got ${JSON.stringify(r.fresh)}`);
ok(JSON.stringify(r.seen) === '["down:aa","down:bb","low-score","down:cc","down:zz"]', `seen until up again, got ${JSON.stringify(r.seen)}`);

if (failures.length) {
  fs.writeFileSync(failuresPath, failures.join("\n") + "\n");
  process.exit(1);
}
