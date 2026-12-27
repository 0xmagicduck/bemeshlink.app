// Channel messages as a radio sends them, built with Node's OpenSSL and not with the code under test: the format of
// MeshCore's docs/payloads.md, src/Utils.cpp (encryptThenMAC) and src/helpers/BaseChatMesh.cpp (sendGroupMessage).
// As a script: reads [{ key (hex) | name, sent, text }, …] on stdin, prints the raw packets in hex.
import nc from "node:crypto";
import { pathToFileURL } from "node:url";

export const secretOf = (name) => nc.createHash("sha256").update(name).digest().subarray(0, 16);

export function sealed(secret, plain) {
  const cipher = nc.createCipheriv("aes-128-ecb", secret, null).setAutoPadding(false);
  const body = Buffer.concat([plain, Buffer.alloc((16 - (plain.length % 16)) % 16)]);
  const encrypted = Buffer.concat([cipher.update(body), cipher.final()]);
  const mac = nc.createHmac("sha256", Buffer.concat([secret, Buffer.alloc(16)])).update(encrypted).digest();
  return Buffer.concat([nc.createHash("sha256").update(secret).digest().subarray(0, 1), mac.subarray(0, 2), encrypted]);
}

export function message(secret, text, { sent = 1797000000, type = 0 } = {}) {
  const head = Buffer.alloc(5);
  head.writeUInt32LE(sent, 0);
  head[4] = type;
  return sealed(secret, Buffer.concat([head, Buffer.from(text)]));
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  let asked = "";
  for await (const chunk of process.stdin) asked += chunk;
  const raw = JSON.parse(asked).map(({ key, name, sent, text }) =>
    "1500" + message(key ? Buffer.from(key, "hex") : secretOf(name), text, { sent }).toString("hex"));     // flood, GRP_TXT, empty path
  console.log(JSON.stringify(raw));
}
