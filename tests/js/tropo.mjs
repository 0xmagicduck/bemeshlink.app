// The tropo page's pure parts, run in a context without a document.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
const context = vm.createContext({ TROPO_MESSAGES: {}, PAGE_LANG: "en", Intl });
vm.runInContext(readFileSync(process.argv[2], "utf8"), context);
const { at, levelOf, upcoming } = context.tropo;
const grid = { south: 49, west: 1, step: 0.5, rows: 2, cols: 3 }, values = [0, 10, 20, 100, 110, 120];
assert.equal(at(grid, values, 49, 1), 0);
assert.equal(at(grid, values, 49.5, 2), 120);
assert.equal(at(grid, values, 49.25, 1.25), 55);
assert.equal(at(grid, values, 40, 0), 0);                       // outside: the edge
assert.equal(at(grid, [0, null, 20, 100, 110, 120], 49.2, 1.2), null);
assert.deepEqual([79, 80, 99, 100, 156, 157].map((v) => levelOf(v, [80, 100, 157])), [0, 1, 1, 2, 2, 3]);
const H = 3600, doc = { step_h: 3, times: Array.from({ length: 32 }, (_, i) => i * 3 * H) };
const steps = upcoming(doc, 4 * H);
assert.equal(steps[0], 1);                                      // 03:00 still runs at 04:00
assert.equal(doc.times[steps.at(-1)], 75 * H);
assert.equal(upcoming(doc, 200 * H).length, 0);
