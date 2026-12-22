// Scales and ticks of the old charts (web/js/10-charts.js), kept as they were so every axis reads the same.

/** A linear map from [d0, d1] to [r0, r1]. */
export const lin = (d0: number, d1: number, r0: number, r1: number) => (v: number) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);

/** At most about n round ticks (steps of 1, 2, 2.5 or 5 × 10^k) covering [lo, hi]. */
export function niceTicks(lo: number, hi: number, n = 5) {
  if (hi <= lo) hi = lo + 1;
  const span = hi - lo, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
  const t: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) t.push(+v.toFixed(10));
  return t;
}

export const shorten = (label: string, n = 28) => (label.length > n ? label.slice(0, n - 1) + "…" : label);

/** A bar with its far end rounded (4 px, the identity's radius), drawn from (x, y) rightwards. */
export const barRight = (x: number, y: number, w: number, h: number) => {
  const r = Math.min(4, w / 2);
  return `M${x},${y} h${w - r} a${r},${r} 0 0 1 ${r},${r} v${h - 2 * r} a${r},${r} 0 0 1 -${r},${r} h-${w - r} Z`;
};

/** The width of a chart label: at most about 6.5 px a character at the charts' 11 px figures (tokens.css). */
export const textW = (s: string) => s.length * 6.5;

/** A left margin wide enough for the longest y tick label, never under the usual 44 px. */
export const leftFor = (labels: string[]) => Math.max(44, Math.ceil(Math.max(0, ...labels.map(textW))) + 10);

/** A repeater's name is mostly capitals, wider than the figures textW() counts. */
const NAME_W = 7.2;
/** The left margin of rows named on the left: room for the longest name, within a share of the chart's width. */
export const nameMargin = (labels: string[], W: number) => Math.min(190, Math.round(W * 0.42), Math.max(64, Math.ceil(Math.max(...labels.map((l) => l.length)) * NAME_W) + 10));
/** A name cut to what its margin holds. */
export const fitName = (label: string, margin: number) => shorten(label, Math.max(6, Math.floor((margin - 10) / NAME_W)));

/** Which ticks keep their label: those that do not run into the one before (a log axis crowds its decades on a phone). */
export function fitTicks(labels: string[], at: number[], gap = 8) {
  let end = -Infinity;
  return labels.map((l, i) => {
    const w = textW(l) / 2, ok = at[i] - w >= end + gap;
    if (ok) end = at[i] + w;
    return ok;
  });
}
