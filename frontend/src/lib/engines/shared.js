// What the map engines share: theme inks read from CSS, the coverage grid decoder, a pointer tip.
// Plain JS like the old modules they come from (web/js/20-map.js, 22-atlas.js, 21-relief.js).
import { statusOf } from "../status";

export const cssv = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
export const isDark = () => document.documentElement.dataset.theme === "dark";
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const st = statusOf;
export const located = (n) => Number.isFinite(n.lat) && Number.isFinite(n.lon) && Math.abs(n.lat) > 0.01;
export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)");

function base64Bytes(text) {
  const s = atob(text), out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

/** The coverage grid's bytes (0..250 = probability, 255 = no data), undoing the zlib-up encoding. */
export async function gridBytes(grid) {
  const raw = base64Bytes(grid.data);
  if (grid.encoding !== "zlib-up") return raw;
  const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate"));
  const out = new Uint8Array(await new Response(stream).arrayBuffer());
  const n = grid.size;
  for (let i = n; i < out.length; i++) out[i] = (out[i] + out[i - n]) & 255;
  return out;
}

/** A small label that follows the pointer over a canvas; the engines' only HTML. */
export function pointerTip(host) {
  const tip = document.createElement("div");
  tip.className = "engine-tip";
  tip.hidden = true;
  host.appendChild(tip);
  return {
    show(ev, html) {
      tip.innerHTML = html;
      tip.hidden = false;
      const box = host.getBoundingClientRect(), r = tip.getBoundingClientRect();
      let left = ev.clientX - box.left + 14, top = ev.clientY - box.top + 14;
      if (left + r.width > box.width - 8) left = Math.max(8, left - r.width - 28);
      if (top + r.height > box.height - 8) top = Math.max(8, top - r.height - 28);
      tip.style.transform = `translate(${left}px, ${top}px)`;
    },
    hide() { tip.hidden = true; },
    remove() { tip.remove(); },
  };
}

export const tipRow = (k, v) => `<span class="engine-tip-row"><span>${esc(k)}</span><span>${v}</span></span>`;
