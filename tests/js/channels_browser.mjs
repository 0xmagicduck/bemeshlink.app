// Drives the channels page in headless Chromium over the DevTools protocol, run by tests/test_channels_browser.py.
// argv: browser websocket URL, page origin, screenshot folder. stdin: { key, wrong }, the private channel's key and another.
import assert from "node:assert/strict";
import fs from "node:fs";

const [, , wsUrl, origin, shots] = process.argv;
const { key, wrong } = JSON.parse(fs.readFileSync(0, "utf8"));
const ws = new WebSocket(wsUrl);
let nextId = 1;
const pending = new Map(), sent = [], errors = [];
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.method === "Network.requestWillBeSent") sent.push(JSON.stringify(msg.params.request));
  if (msg.method === "Runtime.exceptionThrown") errors.push(msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text);
  if (msg.method === "Runtime.consoleAPICalled" || (msg.method === "Log.entryAdded" && msg.params.entry.level === "error" && !/favicon|sw\.js/.test(msg.params.entry.url ?? ""))) errors.push(JSON.stringify(msg.params));
  if (msg.method === "Page.javascriptDialogOpening") send("Page.handleJavaScriptDialog", { accept: true }, msg.sessionId);
  if (msg.id && pending.has(msg.id)) {
    const { ok, ko } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? ko(new Error(JSON.stringify(msg.error))) : ok(msg.result);
  }
};
await new Promise((ok) => { ws.onopen = ok; });
const send = (method, params = {}, sessionId) => new Promise((ok, ko) => {
  const id = nextId++;
  pending.set(id, { ok, ko });
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
});
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));

async function tab(url) {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  const page = (method, params) => send(method, params, sessionId);
  for (const domain of ["Page", "Runtime", "Network", "Log"]) await page(domain + ".enable");
  await page("Emulation.setFocusEmulationEnabled", { enabled: true });      // else a headless window may call itself hidden
  const run = async (expression) => {
    const { result, exceptionDetails } = await page("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    assert.ok(!exceptionDetails, exceptionDetails?.exception?.description + "\n" + expression);
    return result.value;
  };
  const until = async (expression, what = expression) => {
    for (let t = 0; t < 100; t++) { if (await run(expression)) return; await sleep(100); }
    throw new Error(`timeout: ${what}\n${await run("document.body.innerText")}`);
  };
  const type = async (id, text) => { await run(`document.getElementById("${id}").focus()`); await page("Input.insertText", { text }); };
  const press = async (key, code, text) => { for (const kind of ["keyDown", "keyUp"]) await page("Input.dispatchKeyEvent", { type: kind, key, code: key, windowsVirtualKeyCode: code, ...(kind === "keyDown" && text ? { text } : {}) }); };
  const go = async (to) => { await page("Page.navigate", { url: to }); await until(`document.readyState === "complete" && !document.getElementById("ch-add")?.hidden`, "page"); };
  const size = (width, height) => page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  await size(1440, 1000);
  if (url !== "about:blank") await go(url);
  return { page, run, until, type, press, go, size };
}
const held = `(async () => { const db = await new Promise((ok) => { const r = indexedDB.open("bemeshlink-channels"); r.onsuccess = () => ok(r.result); });
  const all = (name) => new Promise((ok) => { const r = db.transaction(name).objectStore(name).getAll(); r.onsuccess = () => ok(r.result); });
  const out = { channels: (await all("channels")).map((c) => [c.kind, c.name, c.aes.extractable, c.mac.extractable, Object.keys(c).sort().join()]), kept: (await all("kept")).length }; db.close(); return out; })()`;
const texts = `[...document.querySelectorAll(".ch-text")].map((p) => p.textContent)`;
const follow = async (t, value, name) => {
  await t.run(`document.getElementById("ch-private-box").open = true`);
  await t.type("ch-key", value);
  if (name) await t.type("ch-name", name);
  await t.press("Enter", 13, "\r");
};

const t = await tab(origin + "/channels");
assert.equal(sent.filter((r) => r.includes("/api/v1/channels")).length, 0, "nothing is read before a channel is chosen");
await t.run(`document.getElementById("ch-public").click()`);
await t.until(`${texts}.length === 5`, "public messages");
assert.ok((await t.run(texts)).includes("<img src=x onerror=alert(1)> & <b>bold</b>"), "markup stays text");
assert.equal(await t.run(`document.querySelectorAll("#ch-messages img, #ch-messages p.ch-text b").length`), 0);
assert.ok(!(await t.run(texts)).some((s) => s.includes("hidden author")), "a hidden name is left out");
await t.run(`document.getElementById("ch-older").click()`);
await t.until(`${texts}.length === 6`, "older messages");

await t.type("ch-hashtag-name", "test");
await t.press("Enter", 13, "\r");
await t.until(`document.getElementById("ch-title").textContent === "#test" && ${texts}.length === 2`, "hashtag channel");

await follow(t, "not a key", "x");
await t.until(`document.getElementById("ch-private-error").textContent.startsWith("This is not a channel key")`);
await t.run(`for (const id of ["ch-key", "ch-name"]) document.getElementById(id).value = ""`);
await follow(t, `meshcore://channel/add?name=Hike&secret=${key}`);
await t.until(`document.getElementById("ch-title").textContent === "Hike" && ${texts}.length === 3`, "private channel");
assert.equal(await t.run(`document.getElementById("ch-key").value + document.getElementById("ch-name").value`), "");
await follow(t, wrong, "Wrong");
await t.until(`document.getElementById("ch-none").textContent.includes("a wrong key gives no error") && !document.getElementById("ch-none").hidden`, "wrong key");
await t.run(`document.getElementById("ch-forget").click()`);
await t.until(`document.querySelectorAll(".ch-channel").length === 3`, "wrong one forgotten");

// the app shares public channels as links too: they stay public, so nothing of them is kept and hidden names apply
await follow(t, "meshcore://channel/add?name=Public&secret=8b3387e9c5cdea6ac9e5edbaa115cd72");
await t.until(`document.getElementById("ch-title").textContent === "Public" && ${texts}.length === 6`, "Public by its link");
await follow(t, "meshcore://channel/add?name=%23test&secret=9cd8fcf22a47333b591d96a2b848b73f", "my label");
await t.until(`document.getElementById("ch-title").textContent === "#test" && document.querySelectorAll(".ch-channel").length === 3`, "#test by its link");

// a reading that brings nothing new, or one message, leaves the focus and the selection where they are
await t.run(`(() => { const d = document.querySelector(".ch-about"); d.open = true; const s = d.querySelector("summary"); s.focus(); getSelection().selectAllChildren(d.querySelector("code")); })()`);
const chosen = await t.run(`getSelection().toString()`);
assert.match(chosen, /^[0-9a-f]{16}$/);
const polls = () => sent.filter((r) => r.includes("/api/v1/channels")).length;
let before = polls();
await t.run(`document.dispatchEvent(new Event("visibilitychange"))`);
while (polls() === before) await sleep(50);
await sleep(300);
assert.deepEqual(await t.run(`[document.activeElement.tagName, getSelection().toString()]`), ["SUMMARY", chosen]);
await t.run(`document.querySelectorAll(".ch-channel")[0].focus()`);
await t.press("Enter", 13, "\r");
await t.until(`document.getElementById("ch-title").textContent === "Public"`);
assert.equal(await t.run(`document.activeElement.className + document.activeElement.getAttribute("aria-current")`), "ch-channeltrue");

// kept across a reload, keys unreadable, public messages not kept
await t.go(origin + "/channels");
await t.until(`document.querySelectorAll(".ch-channel").length === 3 && ${texts}.length === 5`, "after a reload");
const now = await t.run(held);
assert.equal(now.kept, 3);
assert.deepEqual(now.channels.map((c) => c.slice(0, 4)).sort(), [["hashtag", "#test", false, false], ["private", "Hike", false, false], ["public", "Public", false, false]]);
assert.ok(now.channels.every((c) => c[4] === "added,aes,hash,id,kind,mac,name,read,synced"), now.channels[0][4]);

// screenshots, and nothing wider than the screen
const pick = (name) => `[...document.querySelectorAll(".ch-channel")].find((b) => b.textContent.startsWith("${name}")).click()`;
for (const [lang, path] of [["en", "/channels"], ["fr", "/canaux"], ["nl", "/kanalen"]]) {
  await t.go(origin + path);
  await t.until(`${texts}.length === 5`, "messages in " + lang);
  for (const theme of ["light", "dark"]) {
    await t.run(`document.documentElement.dataset.theme = "${theme}"`);
    for (const [width, height] of [[390, 844], [1440, 1000], [320, 700]]) {
      await t.size(width, height);
      await sleep(150);
      assert.ok(await t.run(`document.documentElement.scrollWidth <= innerWidth`), `${lang} ${width}: wider than the screen`);
      if (width === 320) continue;
      const { cssContentSize } = await t.page("Page.getLayoutMetrics");
      const { data } = await t.page("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width, height: Math.ceil(cssContentSize.height), scale: 1 } });
      fs.writeFileSync(`${shots}/channels-${lang}-${width}-${theme}.png`, Buffer.from(data, "base64"));
    }
  }
}

await t.go(origin + "/canaux");
await t.size(390, 844);
await t.run(`document.getElementById("ch-private-box").open = true; document.getElementById("ch-add").scrollIntoView()`);
fs.writeFileSync(`${shots}/channels-fr-390-private-form.png`, Buffer.from((await t.page("Page.captureScreenshot", { format: "png" })).data, "base64"));

// forgotten in one window while another is open: nothing comes back
const u = await tab(origin + "/channels");
await u.until(`document.querySelectorAll(".ch-channel").length === 3 && ${texts}.length === 5`, "second window");
await t.page("Page.bringToFront");
await t.run(pick("Hike"));
await t.until(`${texts}.length === 3`);
await t.run(`document.getElementById("ch-forget").click()`);
await t.until(`document.querySelectorAll(".ch-channel").length === 2`);
await u.page("Page.bringToFront");
await u.run(`document.dispatchEvent(new Event("visibilitychange"))`);
await u.until(`document.querySelectorAll(".ch-channel").length === 2`, "the other window");
const after = await u.run(held);
assert.equal(after.kept, 0);
assert.ok(after.channels.every((c) => c[0] !== "private"));

// a private channel added while a reading is under way still gets its whole window
await u.run(`(async () => { const real = fetch; let first = true; window.fetch = async (...a) => { if (first) { first = false; await new Promise((ok) => setTimeout(ok, 1500)); } return real(...a); }; })()`);
await u.run(`document.dispatchEvent(new Event("visibilitychange"))`);
await follow(u, key, "Late");
await u.until(`document.getElementById("ch-title").textContent === "Late" && ${texts}.length === 3`, "added during a reading");
await u.run(`document.getElementById("ch-forget").click()`);
await u.until(`document.querySelectorAll(".ch-channel").length === 2`);

// a public channel followed while a reading answers loses none of its messages
await u.run(`[...document.querySelectorAll(".ch-channel")].find((b) => b.textContent.startsWith("#test")).click(); document.getElementById("ch-forget").click()`);
await u.until(`document.querySelectorAll(".ch-channel").length === 1`);
await u.run(`(() => { const real = SubtleCrypto.prototype.sign; window.quick = () => { SubtleCrypto.prototype.sign = real; };
  SubtleCrypto.prototype.sign = async function (...a) { await new Promise((ok) => setTimeout(ok, 300)); return real.apply(this, a); }; })()`);
await u.type("ch-hashtag-name", "test");
await u.press("Enter", 13, "\r");
await sleep(50);
await u.run(`document.dispatchEvent(new Event("visibilitychange"))`);
await u.until(`document.getElementById("ch-title").textContent === "#test" && document.getElementById("ch-state").dataset.kind === "done"`);
await sleep(1500);
assert.equal(await u.run(`${texts}.length`), 2, "followed during a reading");
await u.run("quick()");

// a page left open for more than an hour reads everything again: a message withdrawn meanwhile leaves it
await u.run(`document.querySelectorAll(".ch-channel")[0].click()`);
await u.until(`${texts}.length === 6`, "Public again");
assert.equal(await u.run(`document.getElementById("ch-older").hidden`), true);
await u.run(`(() => { const real = fetch, now = Date.now; Date.now = () => now() + 3700e3;
  window.fetch = async (...a) => { const doc = await (await real(...a)).json(); doc.items.pop(); return { ok: true, json: async () => doc }; }; })()`);
await u.run(`document.dispatchEvent(new Event("visibilitychange"))`);
await u.until(`${texts}.length === 5 && !${texts}.includes("Tot straks")`, "withdrawn message gone");

// a browser that keeps nothing: the page says so, and a channel can still be forgotten
const v = await tab("about:blank");
await v.page("Page.addScriptToEvaluateOnNewDocument", { source: `IDBFactory.prototype.open = () => { throw new DOMException("no", "SecurityError"); };` });
await v.go(origin + "/channels");
await v.until(`!document.getElementById("ch-storage").hidden`);
await follow(v, key, "Nowhere");
await v.until(`${texts}.length === 3`, "private channel without storage");
await v.run(`document.getElementById("ch-forget").click()`);
await v.until(`document.querySelectorAll(".ch-channel").length === 0 && document.getElementById("ch-view").hidden`, "forgotten without storage");
assert.ok(!/Nowhere|parking nord/.test(await v.run("document.body.textContent + document.title")), "nothing of it stays in the page");

for (const secret of [key, wrong, Buffer.from(key, "hex").toString("base64"), "Hike", "#test", "%23test"])
  assert.ok(!sent.some((r) => r.toLowerCase().includes(secret.toLowerCase())), "sent: " + secret);
const asked = sent.map((r) => new URL(JSON.parse(r).url)).filter((a) => a.pathname === "/api/v1/channels");
assert.ok(asked.length > 3 && asked.every((a) => /^\?(after=[0-9a-f]{12}\.\d+&)?since=\d+$/.test(a.search)), asked.map(String).join("\n"));
assert.ok(sent.every((r) => new URL(JSON.parse(r).url).origin === origin || JSON.parse(r).url.startsWith("data:")), "third party");
assert.deepEqual(errors, []);
console.log(JSON.stringify({ requests: asked.length }));
ws.close();
process.exit(0);
