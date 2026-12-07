// Regression test for meshinsight/web/scan.js, run by tests/test_scan_page.py: when a picture is
// taken, then a whole upload against a simulated server and bucket (batches, a lost upload that
// finalize reports, a retry). Simulated: no camera, no GPS, no phone.
import fs from "node:fs";
import nc from "node:crypto";

const [, , scriptPath] = process.argv;
const failures = [];
const ok = (cond, what) => { if (!cond) failures.push(what); };

const declared = new Map(), bucket = new Map(), calls = [];
let dropNextPut = 1, finalizeCalls = 0;
const json = (status, data) => ({ status, ok: status < 300, json: async () => data });
const fetch = async (url, o = {}) => {
  calls.push([o.method || "GET", url]);
  if (url.startsWith("https://bucket.example/")) {
    if (dropNextPut > 0) { dropNextPut -= 1; throw new Error("network lost"); }
    const key = url.split("?")[0];
    const body = Buffer.from(await o.body.arrayBuffer());
    ok(o.headers["Content-Type"] === "image/jpeg" && o.headers["x-amz-acl"] === "private", "signed headers sent");
    ok(o.headers["Content-MD5"] === nc.createHash("md5").update(body).digest("base64"), "Content-MD5 matches body");
    bucket.set(key, body.length);
    return { ok: true, status: 200 };
  }
  const body = o.body ? JSON.parse(o.body) : null;
  if (url === "/api/v1/scan/sessions") return json(201, { scan_id: "S".repeat(22), token: "t", server_time_ms: Date.now() + 1500, limits: {} });
  if (url.endsWith("/clock")) return json(200, { synced: true });
  if (url.endsWith("/presign")) {
    ok(body.images.length <= 6, "short batches");
    for (const m of body.images) declared.set(m.idx, m);
    return json(200, { uploads: body.images.map((m) => ({ idx: m.idx, url: `https://bucket.example/${m.idx}.jpg?sig`,
      headers: { "Content-Type": "image/jpeg", "x-amz-acl": "private",
        "Content-MD5": Buffer.from(m.md5, "hex").toString("base64") } })) });
  }
  if (url.endsWith("/finalize")) {
    finalizeCalls += 1;
    const missing = [...declared.keys()].filter((i) => !bucket.has(`https://bucket.example/${i}.jpg`));
    ok(body.count === declared.size, "finalize counts every declared picture");
    return missing.length ? json(409, { error: "incomplete", missing, invalid: [] }) : json(202, { state: "queued", images: declared.size });
  }
  return json(404, {});
};
class FakeBlob {
  constructor(bytes) { this.bytes = bytes; this.size = bytes.length; }
  async arrayBuffer() { return this.bytes.buffer.slice(this.bytes.byteOffset, this.bytes.byteOffset + this.bytes.length); }
}
const stubs = { fetch, navigator: { userAgent: "node" }, document: undefined, crypto: globalThis.crypto, setTimeout, clearTimeout };
const names = ["SCN", "SCS", "scMetres", "scAngle", "scWhyNot", "scFixReady", "scSha256Hex", "scMd5Hex", "scBegin", "scFlush", "scFinish", "scQueue"];
const src = fs.readFileSync(scriptPath, "utf8").replace("document.documentElement.lang", '"fr"');
const api = new Function(...Object.keys(stubs), src + `; return { ${names.join(", ")} };`)(...Object.values(stubs));

// ---------------------------------------------------------------- MD5 against OpenSSL
for (const n of [0, 1, 55, 56, 63, 64, 65, 119, 1000, 300001]) {
  const b = nc.randomBytes(n);
  ok(api.scMd5Hex(new Uint8Array(b)) === nc.createHash("md5").update(b).digest("hex"), `md5 of ${n} bytes`);
}

// ---------------------------------------------------------------- when to take a picture
const cfg = { max_images: 90, max_gps_accuracy_m: 15, max_image_bytes: 1500000, min_image_bytes: 15000, batch_max: 10, consent_version: "v" };
const t = 1_000_000;
const fix = (north, acc = 4, age = 0) => ({ lat: 50.9 + north / 110574, lon: 4.38, acc, t: t - age });
const st = { recording: true, paused: false, shots: [], last: null, compass: null };
ok(api.scWhyNot(st, fix(0), t, cfg) === null, "first picture at once");
ok(api.scWhyNot(st, fix(0, 40), t, cfg) === "imprecise", "imprecise fix waits");
ok(api.scWhyNot(st, fix(0, 20), t, cfg) === "imprecise", "no picture the server would set aside (15 < 20 m)");
// Start waits for a recent fix the server accepts
ok(api.scFixReady({ ...fix(0, 0), acc: 14.9, t }, t, cfg), "precise recent fix: ready");
ok(!api.scFixReady({ ...fix(0, 0), acc: 15.1, t }, t, cfg), "imprecise fix: not ready");
ok(!api.scFixReady({ ...fix(0, 0), acc: 3, t: t - 6000 }, t, cfg), "stale fix: not ready");
ok(!api.scFixReady(null, t, cfg), "no fix: not ready");
ok(api.scWhyNot(st, fix(0, 4, 9000), t, cfg) === "stale-fix", "stale fix waits");
ok(api.scWhyNot({ ...st, paused: true }, fix(0), t, cfg) === "paused", "paused in the background");
const moved = { ...st, last: { lat: 50.9, lon: 4.38, t: t - 3000, heading: 0 } };
ok(api.scWhyNot(moved, fix(2), t, cfg) === "not-moved", "2 m: not yet");
ok(api.scWhyNot(moved, fix(5), t, cfg) === null, "5 m: a picture");
ok(api.scWhyNot({ ...moved, compass: 90 }, fix(1), t, cfg) === null, "turned the camera: a picture");
ok(api.scWhyNot({ ...moved, last: { ...moved.last, t: t - 500 } }, fix(5), t, cfg) === "too-soon", "not twice a second");
ok(api.scWhyNot({ ...st, shots: new Array(90) }, fix(0), t, cfg) === "full", "stops at the limit");
ok(api.scAngle(350, 10) === 20, "angles wrap");

// ---------------------------------------------------------------- one upload
api.SCS.cfg = { ...cfg, min_images: 4 };
await api.scBegin();
ok(api.SCS.sid === "S".repeat(22) && Math.abs(api.SCS.clock.offset_s - 1.5) < 0.5, "session and clock offset");
for (let i = 0; i < 14; i++) {
  const bytes = nc.randomBytes(20000);
  const blob = new FakeBlob(new Uint8Array(bytes));
  const sha = await api.scSha256Hex(blob);
  ok(sha === nc.createHash("sha256").update(bytes).digest("hex"), "sha256 of the picture");
  const md5 = api.scMd5Hex(new Uint8Array(bytes));
  api.SCS.shots.push({ idx: i, blob, sent: false, tries: 0, meta: { idx: i, size: blob.size, sha256: sha, md5, type: "image/jpeg" } });
  await api.scFlush(false);
}
ok(api.SCS.shots.filter((s) => s.sent).length === 11, "two full batches sent while walking, one picture lost");
const result = await api.scFinish();
ok(result.state === "queued" && bucket.size === 14, "after Stop: the rest sent, then queued");
ok(finalizeCalls === 1, "lost picture retried before finalize");
dropNextPut = 0;
bucket.delete("https://bucket.example/3.jpg");               // the bucket lost one: finalize names it
api.SCS.shots[3].sent = true;
finalizeCalls = 0;
const again = await api.scFinish();
ok(again.state === "queued" && finalizeCalls === 2 && bucket.has("https://bucket.example/3.jpg"), "missing picture uploaded again");
ok(!calls.some(([, u]) => /ping|wardrive|bluetooth/i.test(u)), "no ping, no wardrive call");

if (failures.length) { console.log(failures.join("\n")); process.exit(1); }
console.log("ok");
