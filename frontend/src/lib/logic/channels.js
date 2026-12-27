// MeshCore channel messages, read on the reader's device: the site gives everybody the same encrypted packets
// (channels.py), the browser holds the keys. Format and keys checked against the official source (MeshCore
// docs/companion_protocol.md, docs/payloads.md, src/Utils.cpp, src/helpers/BaseChatMesh.cpp).
//
// A GRP_TXT payload: channel hash (1), MAC (2), ciphertext -> time (4), type and attempt (1), "name: text". The channel
// hash is one byte, so many channels share it: only the MAC, HMAC-SHA256 of the ciphertext, tells whose it is.
//
// Plain JS without DOM: tests/test_channels.py runs it under Node.
import { aesEcbDecrypt, channelSecret, hex, sha256 } from "./wardrive-live.js";

/** The channel every radio starts with: its key is published (docs/companion_protocol.md, "Channel Types"). */
export const PUBLIC_KEY = "8b3387e9c5cdea6ac9e5edbaa115cd72";
const NAME_BYTES = 32;          // a node's name on the radio
const PAYLOAD_MAX = 184;        // MAX_PACKET_PAYLOAD
// control characters, and the bidirectional overrides that let a text pass for another (as feedback.py)
const UNSAFE = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069]/g;

export const unhex = (text) => Uint8Array.from(text.match(/../g) ?? [], (pair) => parseInt(pair, 16));
export const unbase64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

/** "#name" as MeshCore derives it, or null: the name as typed, capitals included. */
export function hashtag(text) {
  const name = "#" + text.trim().replace(/^#+/, "");
  return name.length > 1 && !/\s/.test(name) && new TextEncoder().encode(name).length < NAME_BYTES ? name : null;
}
export { channelSecret };

/** What somebody pastes as a key: 32 hexadecimal characters, the same 16 bytes in base64, or a "meshcore://channel/add"
    link. Returns { secret, name } or { error: "long" | "zero" | "format" }. */
export function readKey(text) {
  let key = text.trim(), name = "";
  if (/^meshcore:\/\/channel\/add\?/i.test(key)) {
    const link = new URLSearchParams(key.slice(key.indexOf("?") + 1));
    key = (link.get("secret") ?? "").trim();
    name = (link.get("name") ?? "").trim();
  }
  let secret = null;
  if (/^[0-9a-f]{32}$/i.test(key)) secret = unhex(key);
  else if (/^[A-Za-z0-9+/]{22}(==)?$/.test(key)) secret = unbase64(key.replace(/=+$/, ""));
  else return { error: /^([0-9a-f]{64}|[A-Za-z0-9+/]{43}=?)$/i.test(key) ? "long" : "format" };
  return secret.some((b) => b) ? { secret, name } : { error: "zero" };
}

/** The keys of a channel in a form no page can read back, and its one-byte hash. */
export async function channelKeys(secret) {
  return {
    hash: (await sha256(secret))[0],
    aes: await crypto.subtle.importKey("raw", secret, "AES-CBC", false, ["encrypt", "decrypt"]),
    // the firmware keys the HMAC with the secret followed by 16 zeros: HMAC pads a short key with zeros, so it is the same
    mac: await crypto.subtle.importKey("raw", secret, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]),
  };
}

// the firmware cuts a long message at a byte, not at a character: "stream" leaves out an unfinished last one, and
// "fatal" refuses anything else that is not text
function utf8(bytes) {
  try { return new TextDecoder("utf-8", { fatal: true }).decode(bytes, { stream: true }); } catch { return null; }
}

const clean = (text) => text.replace(/[\t\n\r]+/g, " ").replace(UNSAFE, "").trim();

/** The message of ``payload`` if it belongs to the channel of ``keys``, else null.
 * @returns {Promise<{ sender: string, text: string, sent: number } | null>} sender: "" when the message names none */
export async function openMessage(payload, keys) {
  const cipher = payload.slice(3);
  if (payload.length > PAYLOAD_MAX || !cipher.length || cipher.length % 16 || payload[0] !== keys.hash) return null;
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", keys.mac, cipher));
  if (mac[0] !== payload[1] || mac[1] !== payload[2]) return null;
  const plain = await aesEcbDecrypt(keys.aes, cipher);
  if (plain[4] >> 2) return null;       // not a plain text: the firmware drops it too
  const end = plain.indexOf(0, 5), body = plain.subarray(5, end < 0 ? plain.length : end);
  const at = body.findIndex((b, i) => b === 0x3a && body[i + 1] === 0x20), named = at > 0 && at <= NAME_BYTES;
  const said = utf8(named ? body.subarray(at + 2) : body);
  if (said === null) return null;       // two bytes of MAC let one foreign packet in 65,536 through
  // the app cuts a node's name at 31 bytes, even in the middle of a character (CMD_SET_ADVERT_NAME)
  const sender = named ? clean(new TextDecoder().decode(body.subarray(0, at))) : "", text = clean(said);
  return sender || text ? { sender, text, sent: new DataView(plain.buffer, plain.byteOffset).getUint32(0, true) } : null;
}

/** What names a message to the publisher: its packet hash (decoder.py: packet_hash). */
export async function reference(payload) {
  return hex((await sha256(Uint8Array.of(5, ...payload))).slice(0, 8));
}

/** The digest of a name the publisher keeps out of the public channels (channels.py: name_digest). */
export async function nameDigest(name) {
  return hex(await sha256(new TextEncoder().encode(name.normalize("NFKC").trim().toLowerCase())));
}
