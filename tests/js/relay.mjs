// The report of an owner's description (relay.js), run beside a document of three elements. argv: relay.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createContext, runInContext } from "node:vm";

const source = readFileSync(process.argv[2], "utf8");

async function reported(answer, more = {}) {
  let reloaded = false;
  const asked = [], button = { disabled: false }, on = {};
  const state = { dataset: { sent: "sent", checked: "checked", unsent: "unsent" }, textContent: "", focus() { this.focused = true; } };
  const form = { dataset: { to: "/api/v1/repeaters/k/report" }, querySelector: () => button, addEventListener: (name, work) => { on[name] = work; } };
  const said = { shown: true, querySelector: () => form, remove() { this.shown = false; } };
  const elements = { "rl-described": said, "rl-reported": state, "rl-wrong": { value: "Not true" }, ...more.elements };
  runInContext(source, createContext({ ...more.globals, location: { reload() { reloaded = true; } }, document: { documentElement: { lang: "nl" }, getElementById: (id) => elements[id] },
    fetch: async (url, options) => { asked.push([url, options.method, options.headers["Content-Type"], JSON.parse(options.body)]); return answer(); } }));
  await on.submit({ preventDefault() {} });
  assert.deepEqual(JSON.parse(JSON.stringify(asked)), [["/api/v1/repeaters/k/report", "POST", "application/json", { text: "Not true", lang: "nl" }]]);
  if (reloaded) return "reloaded";
  assert.ok(state.focused);
  return [said.shown, button.disabled, state.dataset.kind, state.textContent];
}

assert.deepEqual(await reported(() => ({ status: 200 })), [false, true, "done", "sent"]);
assert.deepEqual(await reported(() => ({ status: 409 })), [true, false, "error", "checked"]);
assert.equal(await reported(() => ({ status: 404 })), "reloaded");
assert.deepEqual(await reported(() => ({ status: 429 })), [true, false, "error", "unsent"]);
assert.deepEqual(await reported(() => { throw new TypeError("offline"); }), [true, false, "error", "unsent"]);

// its 3D model: the buttons zoom, and a browser that cannot draw it loses the frame only
for (const works of [true, false]) {
  const zoomed = [], on = [], scan = { shown: true, dataset: { model: "/m" }, querySelector: () => "canvas", remove() { this.shown = false; },
    querySelectorAll: () => ["1.25", "0.8"].map((zoom) => ({ dataset: { zoom }, addEventListener: (_, work) => on.push(work) })) };
  const MODEL = { viewer: async (canvas, url) => { assert.deepEqual([canvas, url], ["canvas", "/m"]); if (!works) throw new Error("no WebGL 2"); return { zoom: (times) => zoomed.push(times) }; } };
  assert.deepEqual(await reported(() => ({ status: 200 }), { elements: { "rl-scan": scan }, globals: { MODEL } }), [false, true, "done", "sent"]);
  for (const click of on) click();
  assert.deepEqual([scan.shown, zoomed], works ? [true, [1.25, 0.8]] : [false, []]);
}
