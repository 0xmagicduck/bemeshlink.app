// Headless Chromium over the DevTools protocol, for the scripts that drive the support page.
// argv of each: browser websocket URL, page origin, screenshot folder.
import assert from "node:assert/strict";
import fs from "node:fs";

export const [, , wsUrl, origin, shots] = process.argv;
const ws = new WebSocket(wsUrl);
let nextId = 1;
const pending = new Map();
export const errors = [];
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.method === "Runtime.exceptionThrown") errors.push(msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text);
  if (msg.method === "Log.entryAdded" && /Content Security Policy|violat/i.test(msg.params.entry.text)) errors.push(msg.params.entry.text);
  if (msg.id && pending.has(msg.id)) { const { ok, ko } = pending.get(msg.id); pending.delete(msg.id); msg.error ? ko(new Error(JSON.stringify(msg.error))) : ok(msg.result); }
};
await new Promise((ok) => { ws.onopen = ok; });
const send = (method, params = {}, sessionId) => new Promise((ok, ko) => { const id = nextId++; pending.set(id, { ok, ko }); ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) })); });
export const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));

/** A visitor of their own: storage, theme, language. `before` runs in the page before its script. `gl` "real" is the machine's own WebGL. `beside`: another tab of that visitor. */
export async function visitor({ theme = "light", size = [1440, 900], gl = true, calm = false, before = "", headers, beside } = {}) {
  const { browserContextId } = beside ?? await send("Target.createBrowserContext");
  const { targetId } = await send("Target.createTarget", { url: "about:blank", browserContextId });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  const page = (method, params) => send(method, params, sessionId);
  for (const domain of ["Page", "Runtime", "Network", "Log"]) await page(domain + ".enable");
  if (headers) await page("Network.setExtraHTTPHeaders", { headers });
  await page("Emulation.setFocusEmulationEnabled", { enabled: true });
  await page("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: calm ? "reduce" : "no-preference" }] });
  await page("Page.addScriptToEvaluateOnNewDocument", { source: `try { localStorage.setItem("mi-theme", "${theme}"); } catch {}
    const real = HTMLCanvasElement.prototype.getContext; if (${gl !== "real"}) HTMLCanvasElement.prototype.getContext = function (kind, ...more) { return kind === "webgl2" ? ${gl ? "{ getExtension: () => null }" : "null"} : real.call(this, kind, ...more); };
    try { ${before} } catch {}` });
  const run = async (expression) => {
    const { result, exceptionDetails } = await page("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    assert.ok(!exceptionDetails, exceptionDetails?.exception?.description + "\n" + expression);
    return result.value;
  };
  const until = async (expression, what = expression, seconds = 15) => {
    for (let t = 0; t < seconds * 10; t++) { if (await run(expression)) return; await sleep(100); }
    throw new Error(`timeout: ${what}\n${await run("document.body.innerText")}`);
  };
  const resize = async (width, height) => { await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: width < 600 ? 2 : 1, mobile: width < 600 }); await sleep(80); };
  const go = async (path, ready = `!!document.getElementById("content")?.dataset.view`) => { await page("Page.navigate", { url: "about:blank" }); await page("Page.navigate", { url: origin + path }); await until(`document.readyState === "complete" && ${ready}`, path); };
  const type = async (id, text) => { await run(`document.getElementById("${id}").focus()`); await page("Input.insertText", { text }); };
  const press = async (key, code, text, modifiers = 0) => { for (const kind of ["keyDown", "keyUp"]) await page("Input.dispatchKeyEvent", { type: kind, key, code: key, windowsVirtualKeyCode: code, modifiers, ...(kind === "keyDown" && text ? { text } : {}) }); };
  const click = (id) => run(`document.getElementById("${id}").click()`);
  const shot = async (name, full = false) => {
    await sleep(700);      // the picture fades in
    const { data } = await page("Page.captureScreenshot", { format: "png", captureBeyondViewport: full });
    fs.writeFileSync(`${shots}/${name}.png`, Buffer.from(data, "base64"));
  };
  /** Nothing wider than the screen, no control without a name or too small for a finger, at any size. */
  const sound = async (what) => {
    for (const [w, h] of [[1440, 900], [768, 1024], [390, 844], [320, 640]]) {
      await resize(w, h);
      const found = await run(`(() => { const out = [], seen = (e) => e.checkVisibility() && e.getClientRects().length;
        if (document.documentElement.scrollWidth > innerWidth) out.push("wider than the screen: " + document.documentElement.scrollWidth);
        for (const e of document.querySelectorAll("main :is(a, button, input, select, textarea, summary)")) { if (!seen(e)) continue; const r = e.getBoundingClientRect();
          if (!(e.textContent.trim() || e.getAttribute("aria-label") || e.labels?.length)) out.push("no name: " + e.outerHTML.slice(0, 120));
          if (r.height < 24 && !e.closest("p")) out.push("small: " + e.outerHTML.slice(0, 120) + " " + r.height); }
        for (const e of document.querySelectorAll("main :is(button, h1, h2, h3, label, b)")) if (seen(e) && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== "inline") out.push("cut: " + e.textContent);
        return out; })()`);
      assert.deepEqual(found, [], `${what} at ${w}x${h}`);
    }
    await resize(...size);
  };
  await resize(...size);
  return { browserContextId, page, run, until, go, type, press, click, shot, resize, sound, close: () => send("Target.disposeBrowserContext", { browserContextId }) };
}
export const text = (id) => `document.getElementById("${id}").textContent`;
export const view = `document.getElementById("content").dataset.view`;
