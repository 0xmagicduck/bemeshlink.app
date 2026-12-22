// What the map engines share: theme inks read from CSS, the coverage grid decoder, a pointer tip.
// Plain JS like the old modules they come from (web/js/20-map.js, 22-atlas.js, 21-relief.js).
import { GLYPHS, statusOf } from "../status";

export const cssv = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
export const isDark = () => document.documentElement.dataset.theme === "dark";
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const st = statusOf;

/** Draw a state's symbol (lib/status.ts) in a 16 × 16 box of a canvas context: the same path as StatusMark. */
export function drawGlyph(x, shape, colour, paper, thin = false) {
  const g = GLYPHS[shape], path = new Path2D(g.d), ink = { state: colour, paper };
  x.lineCap = "square";
  x.lineJoin = g.round ? "round" : "miter";
  if (g.halo) { x.lineWidth = g.halo; x.strokeStyle = paper; x.stroke(path); }
  if (g.fill) { x.fillStyle = ink[g.fill]; x.fill(path); }
  if (g.width) { x.lineWidth = thin && g.stroke === "state" ? 1.6 : g.width; x.strokeStyle = ink[g.stroke]; x.stroke(path); }
}
export const located = (n) => Number.isFinite(n.lat) && Number.isFinite(n.lon) && Math.abs(n.lat) > 0.01;
export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)");

function base64Bytes(text) {
  const s = atob(text), out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

/** The outer edge of rings that share their inner borders (a country given province by province): the segments
 *  only one ring draws, chained back into closed rings, without the slivers left where two provinces were
 *  simplified apart. Points keep the order they came in ([lat, lon]).
 *  @param {[number, number][][]} rings @returns {[number, number][][]} */
export function outerRings(rings) {
  const key = (p) => p.join(), seen = new Map();
  for (const ring of rings) for (let i = 0; i < ring.length; i++) {
    const a = ring[i], b = ring[(i + 1) % ring.length], ka = key(a), kb = key(b);
    if (ka === kb) continue;
    const id = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
    if (seen.has(id)) seen.set(id, null); else seen.set(id, [a, b]);
  }
  const next = new Map();
  for (const edge of seen.values()) if (edge) for (const [a, b] of [edge, [edge[1], edge[0]]]) {
    if (!next.has(key(a))) next.set(key(a), []);
    next.get(key(a)).push(b);
  }
  const out = [];
  for (const [start, first] of next) while (first.length) {
    let ring = [start.split(",").map(Number)];
    for (let at = start; ;) {
      const to = next.get(at)?.pop();
      if (!to) break;
      const back = next.get(key(to));
      back.splice(back.findIndex((p) => key(p) === at), 1);   // each segment is walked once
      at = key(to);
      ring.push(to);
      // back on a point already passed: that loop is closed. Cut off here, a gap between two provinces
      // drawn a little apart leaves the border it touches instead of sticking into the country.
      const from = ring.findIndex((p) => key(p) === at);
      if (from === ring.length - 1) continue;
      const loop = ring.slice(from);
      let area = 0;
      for (let i = 1; i < loop.length; i++) area += loop[i - 1][1] * loop[i][0] - loop[i][1] * loop[i - 1][0];
      if (Math.abs(area / 2) > 2.5e-3) out.push(loop);   // square degrees: under some 20 km², a gap or an enclave
      ring = ring.slice(0, from + 1);
      if (at === start) break;
    }
  }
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
