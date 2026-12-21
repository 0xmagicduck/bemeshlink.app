// Runs web/flash.js's flashMd5 (path in argv[2]) under Node and compares it with node:crypto's MD5.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const element = () => ({ textContent: "", dataset: {}, style: {}, hidden: false, addEventListener() {} });
const context = vm.createContext({
  FLASH_MESSAGES: {}, location: { href: "https://example.invalid/flash.html" }, URL, navigator: {},
  document: { getElementById: element, documentElement: { lang: "en" } }, fetch: () => Promise.reject(new Error("offline")),
});
vm.runInContext(readFileSync(process.argv[2], "utf8"), context);
let seed = 42;
const sizes = [0, 1, 55, 56, 63, 64, 65, 1000, 0x9000, 300001];
for (const size of sizes) {
  const bytes = new Uint8Array(size).map(() => (seed = (seed * 1103515245 + 12345) >>> 0) >>> 24);
  const want = createHash("md5").update(bytes).digest("hex");
  const got = context.flashMd5(bytes);
  if (got !== want) { console.error(`size ${size}: ${got} != ${want}`); process.exit(1); }
}
console.log(`md5 ok for ${sizes.length} sizes`);
