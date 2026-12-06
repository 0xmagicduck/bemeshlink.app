// Regression test for meshinsight/web/js/65-wardrive-live.js, run by tests/test_wardrive_live.py:
// packet parsing and AES-ECB against Node's OpenSSL, then a whole session against a simulated
// companion radio. Writes the uploaded items to argv[3] for the server side of the test.
import fs from "node:fs";
import nc from "node:crypto";

const [, , scriptPath, itemsPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };

// ---------------------------------------------------------------- load the dashboard code
const store = {}, posted = [];
const localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
const navigator = {
  bluetooth: {},
  geolocation: { watchPosition: (f) => { f({ coords: { latitude: 50.8466, longitude: 4.3528, accuracy: 8, altitude: 70 }, timestamp: Date.now() }); return 1; } },
};
const fetch = async (url, o) => {
  const body = JSON.parse(o.body);
  posted.push({ url, headers: o.headers, body });
  return { ok: true, status: 200, json: async () => ({ accepted: body.data.length, duplicates: 0 }) };
};
const stubs = {
  $: () => null, document: { addEventListener() {}, visibilityState: "visible" },
  D: { wardrive: { upload_url: "https://example.org/api/v1/wardrive", public_key: "brumesh" } },
  tr: (s, ...v) => (typeof s === "string" ? s : s.map((p, i) => p + (i < v.length ? v[i] : "")).join("")),
  locale: "en", esc: (s) => s, fmtS: (v) => String(v), localStorage, navigator, fetch, isSecureContext: true,
};
const names = ["WDL", "WDS", "wdConnect", "wdPing", "wdGps", "wdOnFrame", "wdChannelSecret", "wdSha256", "wdLoadQueue", "wdUpload",
  "wdFlushRx", "wdParsePacket", "wdAesEcbDecrypt", "wdGroupText", "wdHeardText", "wdMetres", "wdDeferred", "wdSquare"];
const api = new Function(...Object.keys(stubs), fs.readFileSync(scriptPath, "utf8") + `; return { ${names.join(", ")} };`)(...Object.values(stubs));
api.WDL.listenMs = 300;

const sec = await api.wdChannelSecret(api.WDL.channel);
const hash = (await api.wdSha256(sec))[0];
const ecb = (plain) => { const c = nc.createCipheriv("aes-128-ecb", Buffer.from(sec), null); c.setAutoPadding(false); return Buffer.concat([c.update(plain), c.final()]); };
const groupText = (text) => {
  const body = Buffer.concat([Buffer.alloc(5), Buffer.from(text)]);
  return Buffer.concat([Buffer.from([hash, 0xaa, 0xbb]), ecb(Buffer.concat([body, Buffer.alloc((16 - (body.length % 16)) % 16)]))]);
};

// ---------------------------------------------------------------- pure helpers
ok(Buffer.from(sec).equals(nc.createHash("sha256").update(api.WDL.channel).digest().subarray(0, 16)), "channel secret is sha256(name)[:16]");
for (const n of [1, 2, 4]) {
  const plain = nc.randomBytes(16 * n);
  ok(Buffer.from(await api.wdAesEcbDecrypt(sec, new Uint8Array(ecb(plain)))).equals(plain), `AES-ECB, ${n} block(s)`);
}
for (const [plb, path, want] of [[0x01, [0x4e], ["4e"]], [0x02, [0x4e, 0x77], ["4e", "77"]], [0x42, [0x4e, 0x01, 0x77, 0x02], ["4e01", "7702"]]]) {
  const p = api.wdParsePacket(new Uint8Array(Buffer.concat([Buffer.from([0x15, plb, ...path]), groupText("Alice: bm deadbeef")])));
  ok(p && p.type === 5 && p.route === 1 && JSON.stringify(p.path) === JSON.stringify(want) && p.payload[0] === hash, `parse path_len 0x${plb.toString(16)}`);
  ok(p && (await api.wdGroupText(p.payload, sec)) === "Alice: bm deadbeef", `decrypt, path_len 0x${plb.toString(16)}`);
}
const transport = api.wdParsePacket(new Uint8Array([0x14, 1, 2, 3, 4, 0x01, 0x9c, 7, 7]));
ok(transport && transport.route === 0 && transport.path[0] === "9c" && transport.payload.length === 2, "transport codes skipped");
ok(api.wdParsePacket(new Uint8Array([0x15, 0xc1, 1])) === null, "hash size 4 refused");
ok(api.wdParsePacket(new Uint8Array([0x15, 0x05, 1])) === null, "truncated path refused");
ok(api.wdHeardText(new Map([["4e", 12.25], ["77", null]])) === "4E(12.25),77(null)", "heard_repeats text");
ok(api.wdHeardText(new Map()) === "None", "no repeater: None");
ok(Math.abs(api.wdMetres({ lat: 50.85, lon: 4.35 }, { lat: 50.851, lon: 4.35 }) - 111.2) < 1, "distance");

// ---------------------------------------------------------------- a session with a simulated radio
const pub = nc.randomBytes(32);
const channels = [{ name: "Public", key: Buffer.from("8b3387e9c5cdea6ac9e5edbaa115cd72", "hex") }, { name: "", key: Buffer.alloc(16) }, { name: "", key: Buffer.alloc(16) }];
const push = (f) => setTimeout(() => api.wdOnFrame(new Uint8Array(f)), 5);
const echo = (text, plb, path, snr) => push([0x88, (snr * 4) & 255, -90 & 255, 0x15, plb, ...path, ...groupText(text)]);
let sentText = null;
const radio = {
  async writeValue(b) {
    b = Buffer.from(b);
    if (b[0] === 1) {                                       // APP_START -> SELF_INFO
      const f = Buffer.alloc(80); f[0] = 5; f[1] = 1; f[2] = 22; f[3] = 22; pub.copy(f, 4); f.writeUInt32LE(869618, 48); f.write("Bob-T1000", 58); push(f);
    } else if (b[0] === 31) {                               // GET_CHANNEL -> CHANNEL_INFO, or ERR past the last slot
      const ch = channels[b[1]];
      if (!ch) { push([1, 2]); return; }
      const f = Buffer.alloc(50); f[0] = 18; f[1] = b[1]; f.write(ch.name, 2); ch.key.copy(f, 34); push(f);
    } else if (b[0] === 32) {                               // SET_CHANNEL -> OK
      channels[b[1]] = { name: b.subarray(2, 34).toString().replace(/\0.*$/s, ""), key: Buffer.from(b.subarray(34, 50)) }; push([0]);
    } else if (b[0] === 3) {                                // SEND_CHANNEL_TXT_MSG -> OK, then the mesh answers
      sentText = b.subarray(7).toString(); push([0]);
      echo(`Bob-T1000: ${sentText}`, 0x02, [0x4e, 0x99], 3);    // relayed twice: 4E heard us, the SNR is 99's
      echo(`Bob-T1000: ${sentText}`, 0x01, [0x4e], 10.5);       // 4E heard directly
      echo(`Bob-T1000: ${sentText}`, 0x01, [0x77], -7.25);
      // a repeater in the car: too loud to say anything about the street
      push([0x88, 36, -20 & 255, 0x15, 0x01, 0x55, ...groupText(`Bob-T1000: ${sentText}`)]);
      echo("Carol: bm 00000000", 0x01, [0x31], 5);              // somebody else's message: heard in passing
      push([0x88, 20, -80 & 255, 0x11, 0x00, ...pub, ...Buffer.alloc(68), 0x92]);   // a repeater's advert, zero hop
    }
  },
};
navigator.bluetooth.requestDevice = async () => ({
  addEventListener() {},
  gatt: { connect: async () => ({ getPrimaryService: async () => ({ getCharacteristic: async (u) => (u === api.WDL.write ? radio : { addEventListener() {}, startNotifications: async () => {} }) }) }) },
});
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

api.wdGps();
await api.wdConnect();
ok(api.WDS.self.name === "Bob-T1000" && api.WDS.self.freq === 869.618, "self info");
ok(api.WDS.chan.idx === 1 && api.WDS.chan.added && channels[1].name === api.WDL.channel && channels[0].name === "Public", "channel written into the first empty slot");
await api.wdPing();
ok(/^bm [0-9a-f]{8}$/.test(sentText || ""), "the ping carries no position");
const items = () => posted.flatMap((p) => p.body.data);
const tx = items().find((i) => i.type === "TX");
ok(tx && tx.heard_repeats === "4E(10.50),77(-7.25)", `echoes: ${tx && tx.heard_repeats}`);
ok(tx && tx.contact === pub.toString("hex").slice(0, 8).toUpperCase() && tx.power === "0.158w" && tx.radio_freq === "869.618" && tx.altitude_ref === "ellipsoid", "device fields");
ok(posted[0] && posted[0].headers["X-API-Key"] === "brumesh", "public key sent");
api.wdFlushRx(true);
await wait(50); await api.wdUpload(); await wait(50);
const rx = items().filter((i) => i.type === "RX").map((i) => i.heard_repeats).sort();
ok(JSON.stringify(rx) === JSON.stringify([`${pub.toString("hex").slice(0, 8).toUpperCase()}(5.00)`, "31(5.00)"].sort()), `passive hearings: ${rx}`);
ok(api.wdLoadQueue().length === 0, "queue drained");
const before = posted.length;
await api.wdPing();
ok(posted.length === before && api.WDS.sent === 1, "30 s between pings");

// ---------------------------------------------------------------- smart ping
const here = { lat: 50.8466, lon: 4.3528 }, away = { lat: 50.8493, lon: 4.3528 };      // 300 m north
ok(JSON.stringify(api.wdDeferred(here)) === '{"why":"square"}', "smart ping: the square pinged today waits");
ok(api.wdDeferred(away) === null, "smart ping: a new square pings");
ok(api.wdSquare(here) !== api.wdSquare(away), "squares differ 300 m apart");
// the published map: a 300 m cell (the server's lattice around the region centre) with 12 pings
const kx = 111.32 * Math.cos(50.8503 * Math.PI / 180), ky = 110.574;
const ci = Math.round((away.lon - 4.3517) * kx / 0.3), cj = Math.round((away.lat - 50.8503) * ky / 0.3);
stubs.D.wardrive.cells = { step_m: 300, rows: [[+(50.8503 + cj * 0.3 / ky).toFixed(5), +(4.3517 + ci * 0.3 / kx).toFixed(5), 12, 9, 0.5, 0.6]] };
ok(JSON.stringify(api.wdDeferred(away)) === '{"why":"cell","n":12}', "smart ping: a well measured cell waits");
store["mi-wd-smart"] = "0";
ok(api.wdDeferred(here) === null && api.wdDeferred(away) === null, "smart ping off: nothing waits");
delete store["mi-wd-smart"];

if (itemsPath) fs.writeFileSync(itemsPath, JSON.stringify(items()));
if (failures.length) { console.error(failures.map((f) => "FAIL " + f).join("\n")); process.exit(1); }
console.log("ok");
