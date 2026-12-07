// Drives the street scan page in headless Chromium over the DevTools protocol, run by
// tests/test_scan_browser.py: phone viewport, fake camera (--use-fake-device-for-media-stream),
// a simulated walk through Emulation.setGeolocationOverride, consent, Start, Stop, then waits for
// the scan to be queued. Simulated: Chromium is not Safari on an iPhone nor Chrome on Android.
// argv: browser websocket URL, page URL, screenshot folder, device ("iphone" | "android")
import fs from "node:fs";

const [, , wsUrl, pageUrl, shots, device = "iphone"] = process.argv;
const DEVICES = {
  iphone: { width: 390, height: 844, dpr: 3, ua: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1" },
  android: { width: 412, height: 915, dpr: 2.625, ua: "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36" },
};
const dev = DEVICES[device];
const ws = new WebSocket(wsUrl);
let nextId = 1;
const pending = new Map();
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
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
const origin = new URL(pageUrl).origin;

await send("Browser.grantPermissions", { origin, permissions: ["geolocation", "videoCapture"] });
const { targetId } = await send("Target.createTarget", { url: "about:blank" });
const { sessionId: s } = await send("Target.attachToTarget", { targetId, flatten: true });
const page = (method, params) => send(method, params, s);
await page("Page.enable");
await page("Runtime.enable");
await page("Emulation.setDeviceMetricsOverride", { width: dev.width, height: dev.height, deviceScaleFactor: dev.dpr, mobile: true });
await page("Emulation.setUserAgentOverride", { userAgent: dev.ua });
await page("Emulation.setTouchEmulationEnabled", { enabled: true });
const walk = (m, heading) => page("Emulation.setGeolocationOverride", {
  latitude: 50.899 + m / 110574, longitude: 4.38, accuracy: 4 + (Math.round(m) % 4) * 0.3, heading, speed: 1.3 });
await walk(0, 0);
const evaluate = async (expr) => (await page("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result.value;
const shot = async (name) => {
  const { data } = await page("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(`${shots}/${device}-${name}.png`, Buffer.from(data, "base64"));
};
const until = async (expr, ms, what) => {
  for (let t = 0; t < ms; t += 200) { if (await evaluate(expr)) return; await sleep(200); }
  throw new Error("timeout: " + what + " / status: " + (await evaluate("(document.getElementById('sc-status')||{}).textContent + ' | ' + (document.getElementById('sc-result')||{}).textContent")));
};

await page("Page.navigate", { url: pageUrl });
await until("document.readyState === 'complete' && !!document.getElementById('sc-allow')", 10000, "page");
await shot("1-consent");
await evaluate("document.getElementById('sc-agree').click()");
await evaluate("document.getElementById('sc-allow').click()");
await until("!document.getElementById('sc-live').hidden", 15000, "camera and location");
await sleep(1000);
await evaluate("document.getElementById('sc-start').click()");
await until("!document.getElementById('sc-stop').hidden", 10000, "recording");
for (let k = 1; k <= 40; k++) {                       // 40 steps of 1.5 m, there and back
  await walk(k <= 20 ? k * 1.5 : (40 - k) * 1.5 + 0.7, k <= 20 ? 0 : 180);
  await sleep(450);
}
await shot("2-recording");
const taken = await evaluate("+document.getElementById('sc-shots').textContent");
await evaluate("document.getElementById('sc-stop').click()");
await until("/queued|waiting|attente|Waiting/i.test(document.getElementById('sc-result').textContent)", 30000, "queued");
await shot("3-queued");
console.log(JSON.stringify({ taken, text: await evaluate("document.getElementById('sc-result').textContent") }));
ws.close();
process.exit(0);
