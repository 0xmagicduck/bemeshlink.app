// frontend/src/lib/logic/channels.js against messages built with OpenSSL (channel_packets.mjs) and the keys MeshCore
// publishes. Run by tests/test_channels.py. Every name and text here is invented.
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import { message, sealed, secretOf } from "./channel_packets.mjs";

const L = await import(pathToFileURL(process.argv[2]).href);
const bytes = (b) => new Uint8Array(b);
const open = async (payload, secret) => L.openMessage(bytes(payload), await L.channelKeys(bytes(secret)));
const PUBLIC = Buffer.from(L.PUBLIC_KEY, "hex"), TEST = secretOf("#test");

// docs/companion_protocol.md: the Public key, and "#test"
assert.equal(PUBLIC.toString("base64"), "izOH6cXN6mrJ5e26oRXNcg==");
assert.equal(Buffer.from(await L.channelSecret("#test")).toString("hex"), "9cd8fcf22a47333b591d96a2b848b73f");
assert.equal((await L.channelKeys(bytes(PUBLIC))).hash, 0x11);
assert.equal((await L.channelKeys(bytes(TEST))).hash, 0xd9);

// a message, on both kinds of channel
assert.deepEqual(await open(message(PUBLIC, "Alpha: bonjour", { sent: 1797000123 }), PUBLIC), { sender: "Alpha", text: "bonjour", sent: 1797000123 });
assert.deepEqual(await open(message(TEST, "Été ⛰: ça marche: oui"), TEST), { sender: "Été ⛰", text: "ça marche: oui", sent: 1797000000 });
assert.equal((await open(message(TEST, "Alpha: third try", { type: 3 }), TEST)).text, "third try");

// another channel, a wrong MAC, damaged bytes
assert.equal(await open(message(PUBLIC, "Alpha: x"), TEST), null);
for (const at of [1, 2, 3, 18]) {
  const damaged = message(TEST, "Alpha: x");
  damaged[at] ^= 1;
  assert.equal(await open(damaged, TEST), null, `byte ${at}`);
}

// the hash is one byte: another channel with the same one is told apart by the MAC, and read with its own key
let twin = 0;
while (L.unhex(Buffer.from(sealed(secretOf("#t" + twin), Buffer.alloc(16))).toString("hex"))[0] !== 0xd9) twin++;
const other = secretOf("#t" + twin), theirs = message(other, "Bravo: elsewhere");
assert.equal(theirs[0], 0xd9);
assert.equal(await open(theirs, TEST), null);
assert.equal((await open(theirs, other)).text, "elsewhere");

// what is not a text message, or not text at all, though its MAC is right
assert.equal(await open(message(TEST, "Alpha: x", { type: 1 << 2 }), TEST), null);
assert.equal(await open(message(TEST, Buffer.from([0x41, 0x3a, 0x20, 0xff, 0xfe, 0x41])), TEST), null);
assert.equal(await open(message(TEST, ""), TEST), null);
for (const size of [0, 1, 3, 10, 18]) assert.equal(await open(Buffer.alloc(size, 0xd9), TEST), null, `${size} bytes`);
assert.equal(await open(message(TEST, "A: " + "x".repeat(200)), TEST), null);       // longer than a packet can be

// a text the radio cut in the middle of its last character keeps the rest; a hole elsewhere does not
assert.equal((await open(message(TEST, Buffer.from("A: caf\u00e9 \u{1f4e1}").subarray(0, -2)), TEST)).text, "café");
assert.equal(await open(message(TEST, Buffer.concat([Buffer.from("A: caf"), Buffer.from([0xc3]), Buffer.from("x")])), TEST), null);

// a name the app cut in the middle of a character still signs its messages
assert.deepEqual(await open(message(TEST, Buffer.concat([Buffer.from("Relais du plateau \u{1f3d4}").subarray(0, -1), Buffer.from(": hello")])), TEST),
  { sender: "Relais du plateau \ufffd", text: "hello", sent: 1797000000 });

// what strangers write: no control or direction character, a name no longer than a radio's, markup left as text
assert.deepEqual(await open(message(TEST, "Al\u202epha\u0007: a\u2066b\r\n\u0085c"), TEST), { sender: "Alpha", text: "ab c", sent: 1797000000 });
assert.deepEqual(await open(message(TEST, "x".repeat(33) + ": y"), TEST), { sender: "", text: "x".repeat(33) + ": y", sent: 1797000000 });
assert.equal((await open(message(TEST, "no name at all"), TEST)).sender, "");
assert.equal((await open(message(TEST, "A: <img src=x onerror=alert(1)>"), TEST)).text, "<img src=x onerror=alert(1)>");

// the keys in memory cannot be read back
const keys = await L.channelKeys(bytes(TEST));
for (const key of [keys.aes, keys.mac]) {
  assert.equal(key.extractable, false);
  await assert.rejects(crypto.subtle.exportKey("raw", key));
}

// what people type
const hexKey = TEST.toString("hex");
const read = (text) => { const k = L.readKey(text); return k.secret ? [Buffer.from(k.secret).toString("hex"), k.name] : k.error; };
assert.deepEqual(read(` ${hexKey.toUpperCase()}\n`), [hexKey, ""]);
assert.deepEqual(read(TEST.toString("base64")), [hexKey, ""]);
assert.deepEqual(read(TEST.toString("base64").replace(/=+$/, "")), [hexKey, ""]);
assert.deepEqual(read(`meshcore://channel/add?name=Les%20amis&secret=${hexKey}`), [hexKey, "Les amis"]);
assert.equal(read("meshcore://channel/add?name=x"), "format");
assert.equal(read(`meshcore://contact/add?secret=${hexKey}`), "format");
assert.equal(read(hexKey + hexKey), "long");
assert.equal(read("0".repeat(32)), "zero");
for (const text of ["", "#test", hexKey.slice(1), hexKey + "0", "z".repeat(32)]) assert.equal(read(text), "format", text);
assert.equal(L.hashtag(" test "), "#test");
assert.equal(L.hashtag("##Test"), "#Test");
for (const text of ["", "#", "two words", "x".repeat(31)]) assert.equal(L.hashtag(text), null, text);

// what Python must give for the same bytes
const packet = message(TEST, "Alpha: x");
console.log(JSON.stringify({
  payload: packet.toString("hex"), reference: await L.reference(bytes(packet)),
  digests: Object.fromEntries(await Promise.all(["Alpha", " ÉTÉ ⛰ ", "ﬁn Ⅳ", "Straße"].map(async (n) => [n, await L.nameDigest(n)]))),
}));
