// Regression test for the watch logic of meshinsight/web/js/86-pwa.js, run by
// tests/test_watch.py: a watched repeater that just went down is reported once,
// from the fresh poll first and from the snapshot when the poll does not know it.
import fs from "node:fs";

const [, , scriptPath, failuresPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };

const { watchTransitions } = new Function(`${fs.readFileSync(scriptPath, "utf8")}; return { watchTransitions };`)();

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

if (failures.length) {
  fs.writeFileSync(failuresPath, failures.join("\n") + "\n");
  process.exit(1);
}
