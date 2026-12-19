// Gzip size of the app's own inline JS and CSS (fonts, data and vendor scripts are __TOKENS__ filled
// by render.py, so the built template holds only what the app adds). Warns past the spec's budget.
import { readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

// 320 KB: all 15 views, TanStack Table and cmdk in one page; the legacy page plus Leaflet weighed about as much
const BUDGET = 320 * 1024;
const page = readFileSync(new URL("../../meshinsight/web/app/index.html", import.meta.url), "utf8");
const inline = [...page.matchAll(/<(script|style)\b[^>]*>([\s\S]*?)<\/\1>/g)]
  .map((m) => m[2]).filter((body) => !/^\s*__[A-Z_]+__\s*$/.test(body)).join("\n");
const size = gzipSync(inline).length;
console.log(`app JS+CSS: ${(size / 1024).toFixed(1)} KB gzip (budget ${BUDGET / 1024} KB)`);
if (size > BUDGET) console.warn("warning: over the size budget");
