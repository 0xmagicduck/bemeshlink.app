// The report of an owner's description (relay.js), run beside a document of three elements. argv: relay.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createContext, runInContext } from "node:vm";

const source = readFileSync(process.argv[2], "utf8");

async function reported(answer) {
  let reloaded = false;
  const asked = [], button = { disabled: false }, on = {};
  const state = { dataset: { sent: "sent", checked: "checked", unsent: "unsent" }, textContent: "", focus() { this.focused = true; } };
  const form = { dataset: { to: "/api/v1/repeaters/k/report" }, querySelector: () => button, addEventListener: (name, work) => { on[name] = work; } };
  const said = { shown: true, querySelector: () => form, remove() { this.shown = false; } };
  const elements = { "rl-described": said, "rl-reported": state, "rl-wrong": { value: "Not true" } };
  runInContext(source, createContext({ location: { reload() { reloaded = true; } }, document: { documentElement: { lang: "nl" }, getElementById: (id) => elements[id] },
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
