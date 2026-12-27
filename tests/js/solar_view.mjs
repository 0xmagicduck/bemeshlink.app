// The sun page over the camera, with simulated sensors: from an orientation event to the sentence the person reads. The document is
// a stand-in and the clock stands still; it says nothing about a real phone. argv: solar.js
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const NOW = Date.parse("2026-12-21T11:41:00Z");                 // the sun due south over Brussels, 15.8 degrees high
const tick = () => new Promise((done) => setImmediate(done));

function open({ ios = false } = {}) {
  const fields = { "so-place": "50.85,4.35", "so-day": "12-21", "so-lens": "68" }, nodes = {}, listeners = {}, frames = [], cameras = [], locks = [], lines = [];
  let clock = 0;
  const pen = new Proxy({ fillText: (text, x) => lines.push([text, x]) }, { get: (own, key) => own[key] ?? (() => {}), set: () => true });
  const node = (id) => nodes[id] ??= { id, value: fields[id] ?? "", dataset: {}, hidden: false, textContent: "", clientWidth: 400, clientHeight: 800, open: false,
    replaceChildren() {}, append() {}, setAttribute() {}, checkValidity: () => true, reportValidity: () => true, getContext: () => pen, play: async () => {},
    showModal() { this.open = true; }, close() { this.open = false; this.onclose(); } };
  const on = (name, call) => (listeners[name] ??= new Set()).add(call), off = (name, call) => listeners[name]?.delete(call);
  const document = { visibilityState: "visible", getElementById: node, querySelectorAll: () => [], createElement: () => node(Symbol()), createElementNS: () => node(Symbol()),
    addEventListener: on, removeEventListener: off };
  class DeviceOrientationEvent {}
  if (ios) DeviceOrientationEvent.prototype.webkitCompassHeading = 0;
  class Clock extends Date { constructor(...a) { super(...(a.length ? a : [NOW])); } static now() { return NOW; } }
  const context = vm.createContext({ SOLAR_MESSAGES: {}, PAGE_LANG: "en", Intl, Date: Clock, document, DeviceOrientationEvent, addEventListener: on, removeEventListener: off,
    window: { orientation: 0 }, devicePixelRatio: 1, performance: { now: () => clock }, requestAnimationFrame: (f) => frames.push(f), setTimeout: (f, ms, ...a) => setTimeout(f, ms, ...a).unref(),
    navigator: { mediaDevices: { getUserMedia: () => new Promise((give) => cameras.push(() => { const track = { live: true, stop() { this.live = false; } }; cameras.tracks.push(track); give({ getTracks: () => [track] }); })) },
      wakeLock: { request: async () => { const lock = { held: true, release() { this.held = false; } }; locks.push(lock); return lock; } } } });
  cameras.tracks = [];
  vm.runInContext(readFileSync(process.argv[2], "utf8"), context);
  // the phone upright, its camera `az` from the sensors' own north and `el` up
  const point = (type, az, el, more = {}) => { for (const call of [...listeners[type] ?? []]) call({ type, alpha: (360 - az) % 360, beta: 90 + el, gamma: 0, absolute: type.endsWith("absolute"), ...more }); };
  const read = () => { clock += 1000; lines.length = 0; frames.splice(0).forEach((f) => f()); return `${nodes["so-say"]?.textContent} | ${nodes["so-verdict"]?.textContent} | ${nodes["so-aim"]?.textContent}`; };
  return { node, point, read, cameras, locks, lines, listeners, document };
}
const D = 2.65;                                                 // magnetic declination in Brussels that day
const android = (page, az, el, gyro = az + 70) => { page.point("deviceorientationabsolute", az - D, el); page.point("deviceorientation", gyro, el); };

{ // Android: the compass, declination added, gives a provisional answer; the sun or a landmark a firm one
  const page = open();
  page.node("so-open").onclick(); await tick();
  android(page, 180, 30); await tick(); page.cameras[0](); await tick(); await tick();
  assert.match(page.read(), /between 11:3\d and 13:4\d, about 15\.8° high\. What reaches the cross hides it\. By the compass alone.*Cross: 180° S, 30° high\. North: compass, ± 15°/);
  const noon = page.lines.find(([text]) => text === "13:00");
  assert.ok(noon[1] > 200, "13:00 is to the right of the cross");                   // west is right when facing south
  android(page, 180, 5);
  assert.match(page.read(), /What stops at the cross does not hide it\. By the compass alone/);
  // the compass is 20 degrees off, the cross on the sun
  android(page, 200, 15.8, 250); page.node("so-sun").onclick();
  assert.match(page.read(), /too close to tell.*Cross: 180° S, 16° high\. North: set on the sun, ± 5°/);
  android(page, 260, 30, 270);                                                      // metal bends the compass; the gyroscope says 20 degrees to the right
  assert.match(page.read(), /What reaches the cross hides it\. \| Cross: 200° S/);
  // the level is 4 degrees off: north and height are trusted less; 9 degrees: refused
  android(page, 180, 11.8, 250); page.node("so-sun").onclick();
  assert.match(page.read(), /± 7°/);
  android(page, 180, 25, 250); page.node("so-sun").onclick();
  assert.match(page.read(), /The phone points 25° high and the sun is 16° high: aim again/);
  page.node("so-bearing").value = "150"; page.node("so-mark").onclick();
  assert.match(page.read(), /Cross: 150° SE, 25° high\. North: set on a landmark/);
  // hidden, the gyroscope loses its zero: closed, camera off, nothing listens any more
  page.document.visibilityState = "hidden"; page.listeners.visibilitychange.forEach((call) => call());
  assert.equal(page.node("so-ar").open, false);
  assert.match(page.node("so-state").textContent, /set north again/);
  assert.deepEqual([page.cameras.tracks[0].live, page.locks[0].held], [false, false]);
  assert.deepEqual(["visibilitychange", "deviceorientation", "deviceorientationabsolute"].map((name) => page.listeners[name].size), [0, 0, 0]);
}

{ // iOS: an arbitrary zero, and a compass for the top edge that flips past vertical and says -1 when it knows nothing
  const page = open({ ios: true });
  const phone = (az, el, heading, accuracy) => page.point("deviceorientation", az, el, { absolute: undefined, webkitCompassHeading: heading, webkitCompassAccuracy: accuracy });
  page.node("so-open").onclick(); await tick();
  phone(50, 10, 0, -1); await tick(); page.cameras[0](); await tick();
  assert.match(page.read(), /^Lean the phone back/);
  phone(50, -45, 0, -1);
  assert.match(page.read(), /^Lean the phone back/);
  phone(50, -45, 180 - D, 20);
  assert.match(page.read(), /Cross: 180° S, -45° high\. North: compass, ± 20°/);
  phone(50, 12, 0, 10);
  assert.match(page.read(), /Cross: 180° S, 12° high/);
}

{ // closed while the phone asks for the camera, then opened again: no camera stays on
  const page = open();
  for (const i of [0, 1]) {
    page.node("so-open").onclick(); await tick();
    android(page, 180, 10); await tick();
    assert.equal(page.cameras.length, i + 1);
    if (!i) page.node("so-ar").close();
  }
  page.cameras[0](); await tick(); await tick();
  assert.equal(page.cameras.tracks[0].live, false);
  assert.equal(page.node("so-video").srcObject, null);                              // nor does the late one take the picture of the second view
  page.cameras[1](); await tick(); await tick();
  assert.equal(page.cameras.tracks[1].live, true);
  page.node("so-ar").close(); await tick();
  assert.deepEqual([page.cameras.tracks.some((track) => track.live), page.locks.some((lock) => lock.held)], [false, false]);
}

{ // coordinates out of range: no figures of another place, no camera
  const page = open();
  page.node("so-place").value = ""; page.node("so-lon").checkValidity = () => false;
  page.node("so-place").onchange();
  assert.equal(page.node("so-view").hidden, true);
  page.node("so-open").onclick(); await tick();
  assert.equal(page.listeners.deviceorientation, undefined);
}
