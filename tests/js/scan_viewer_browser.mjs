// Drives the private viewer in headless Chromium (software WebGL2): token, list, open the walk,
// wait for the splats, a screenshot, step to the next capture, another screenshot.
// argv: browser websocket URL, page URL, screenshot folder, admin token
import fs from "node:fs";

const [, , wsUrl, pageUrl, shots, token] = process.argv;
const ws = new WebSocket(wsUrl);
let nextId = 1;
const pending = new Map();
const consoleLines = [];
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.method === "Runtime.exceptionThrown") consoleLines.push("exception: " + JSON.stringify(msg.params.exceptionDetails).slice(0, 400));
  if (msg.method === "Runtime.consoleAPICalled") consoleLines.push(msg.params.type + ": " + msg.params.args.map((a) => a.value).join(" "));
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
const { targetId } = await send("Target.createTarget", { url: "about:blank" });
const { sessionId: s } = await send("Target.attachToTarget", { targetId, flatten: true });
const page = (method, params) => send(method, params, s);
await page("Page.enable");
await page("Runtime.enable");
await page("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
const evaluate = async (expr) => (await page("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result.value;
const shot = async (name) => {
  const { data } = await page("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(`${shots}/viewer-${name}.png`, Buffer.from(data, "base64"));
};
const until = async (expr, ms, what) => {
  for (let t = 0; t < ms; t += 200) { if (await evaluate(expr)) return; await sleep(200); }
  throw new Error("timeout: " + what + " / " + (await evaluate("(document.getElementById('sv-status')||{}).textContent")) + " / " + consoleLines.join(" | "));
};
await page("Page.navigate", { url: pageUrl });
await until("document.readyState === 'complete' && !!document.getElementById('sv-token')", 10000, "page");
await evaluate(`document.getElementById('sv-token').value = ${JSON.stringify(token)}; document.getElementById('sv-login').requestSubmit(); true`);
await until("!document.getElementById('sv-main').hidden && document.querySelectorAll('#sv-list button').length > 0", 10000, "list");
await sleep(500);
await shot("1-map");
await evaluate("document.querySelector('#sv-list button').click(); true");
await until("/gaussiennes/.test(document.getElementById('sv-status').textContent)", 20000, "scene");
await sleep(2500);
await shot("2-scene");
await evaluate("document.getElementById('sv-next').click(); document.getElementById('sv-next').click(); true");
await sleep(1500);
await shot("3-next");
const out = { capture: await evaluate("document.getElementById('sv-capture').textContent"),
  photo: await evaluate("document.getElementById('sv-photo-img').src.includes('/view/')"), console: consoleLines };
console.log(JSON.stringify(out));
ws.close();
process.exit(0);
