/* meshinsight dashboard — vanilla JS + SVG, no dependency. Data: <script id="report"> */
(function () {
  "use strict";
  const D = JSON.parse(document.getElementById("report").textContent);
  const NS = "http://www.w3.org/2000/svg";
  const $ = (s, r = document) => r.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const NODES = new Map(D.nodes.map((n) => [n.pk, n]));
  const OBS = new Map(D.observers.map((o) => [o.id, o]));
  const nameOf = (pk) => (NODES.get(pk) || {}).name || (OBS.get(pk) || {}).name || (pk ? pk.slice(0, 8) : "?");
  const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: 0 }));
  const fmtS = (v, d = 1) => (v === null || v === undefined ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d));
  const pct = (v, d = 0) => (v === null || v === undefined ? "—" : fmt(v * 100, d) + "%");
  const compact = (v) => (v >= 1e6 ? fmt(v / 1e6, 1) + "M" : v >= 1e4 ? fmt(v / 1e3, 0) + "K" : fmt(v, 0));
  function ago(h) {
    if (h === null || h === undefined) return "—";
    if (h < 1 / 60) return "<1 min";
    if (h < 1) return fmt(h * 60, 0) + " min";
    if (h < 48) return fmt(h, 1) + " h";
    return fmt(h / 24, 1) + " d";
  }
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const STATUS = {
    up: { label: "Up", color: "--good", icon: "✓", shape: "circle" },
    uncertain: { label: "Uncertain", color: "--warning", icon: "?", shape: "diamond" },
    "likely-down": { label: "Likely down", color: "--serious", icon: "▼", shape: "tri" },
    down: { label: "Down", color: "--critical", icon: "✕", shape: "cross" },
    idle: { label: "Advert only", color: "--idle", icon: "○", shape: "ring" },
    retired: { label: "Retired (≥72 h)", color: "--retired", icon: "–", shape: "small" },
  };
  const st = (s) => STATUS[s] || { label: s, color: "--idle", icon: "·", shape: "circle" };
  const pill = (s) => `<span class="pill"><span class="dot" style="background:var(${st(s).color})"></span>${st(s).icon} ${esc(st(s).label)}</span>`;
  function svg(tag, attrs = {}, parent) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  // ------------------------------------------------------------------ tooltip
  const tip = $("#tip");
  function showTip(ev, html) {
    tip.innerHTML = html;
    tip.style.display = "block";
    const r = tip.getBoundingClientRect();
    let x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - 14;
    if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - 14;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }
  const hideTip = () => (tip.style.display = "none");
  const row = (k, v) => `<div class="r"><span>${esc(k)}</span><span>${v}</span></div>`;
  // ------------------------------------------------------------------ scales
  const lin = (d0, d1, r0, r1) => (v) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);
  function niceTicks(lo, hi, n = 5) {
    if (hi <= lo) hi = lo + 1;
    const span = hi - lo, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
    const t = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) t.push(+v.toFixed(10));
    return t;
  }
  function frame(host, h, m = { l: 44, r: 14, t: 10, b: 26 }) {
    host.innerHTML = "";
    const W = Math.max(280, host.clientWidth || 600);
    const s = svg("svg", { viewBox: `0 0 ${W} ${h}`, width: "100%", height: h, role: "img" }, host);
    return { s, W, H: h, m, iw: W - m.l - m.r, ih: h - m.t - m.b };
  }
  // ------------------------------------------------------------ line chart
  function lineChart(host, o) {
    const F = frame(host, o.height || 220);
    const { s, m, iw, ih } = F;
    const xs = o.x;
    const all = o.series.flatMap((se) => se.values.filter((v) => v !== null));
    if (o.band) all.push(...o.band.filter((v) => v !== null));
    const yMax = Math.max(o.yMin ?? 0, ...all) * 1.08 || 1;
    const yMin = o.yMin ?? 0;
    const X = lin(xs[0], xs[xs.length - 1], m.l, m.l + iw), Y = lin(yMin, o.yMaxFixed ?? yMax, m.t + ih, m.t);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(yMin, o.yMaxFixed ?? yMax, 4)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = o.fmtY ? o.fmtY(t) : compact(t);
    }
    const nx = Math.min(7, xs.length);
    for (let i = 0; i < nx; i++) {
      const k = Math.round((i * (xs.length - 1)) / Math.max(1, nx - 1));
      svg("text", { x: X(xs[k]), y: F.H - 6, "text-anchor": i === 0 ? "start" : i === nx - 1 ? "end" : "middle" }, s).textContent = o.fmtX(xs[k]);
    }
    svg("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, class: "axis", stroke: "var(--axis)" }, s);
    if (o.band) {
      const pts = xs.map((x, i) => (o.band[i] === null ? null : `${X(x)},${Y(o.band[i])}`)).filter(Boolean);
      if (pts.length > 1) svg("polyline", { points: pts.join(" "), fill: "none", stroke: "var(--ink-2)", "stroke-width": 1.5, "stroke-dasharray": "4 3", opacity: 0.8 }, s);
    }
    for (const se of o.series) {
      const pts = xs.map((x, i) => (se.values[i] === null ? null : [X(x), Y(se.values[i])])).filter(Boolean);
      if (se.area && pts.length) svg("path", { d: `M${pts[0][0]},${m.t + ih} L${pts.map((p) => p.join(",")).join(" L")} L${pts[pts.length - 1][0]},${m.t + ih} Z`, fill: se.color, opacity: 0.1 }, s);
      svg("polyline", { points: pts.map((p) => p.join(",")).join(" "), fill: "none", stroke: se.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, s);
      if (pts.length) svg("circle", { cx: pts[pts.length - 1][0], cy: pts[pts.length - 1][1], r: 4, fill: se.color, stroke: "var(--surface)", "stroke-width": 2 }, s);
    }
    const cross = svg("line", { y1: m.t, y2: m.t + ih, stroke: "var(--axis)", "stroke-width": 1, visibility: "hidden" }, s);
    const hit = svg("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" }, s);
    hit.addEventListener("mousemove", (ev) => {
      const r = s.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * F.W;
      let k = 0, best = Infinity;
      xs.forEach((x, i) => { const d = Math.abs(X(x) - px); if (d < best) { best = d; k = i; } });
      cross.setAttribute("x1", X(xs[k])); cross.setAttribute("x2", X(xs[k])); cross.setAttribute("visibility", "visible");
      let h = `<b>${esc(o.fmtX(xs[k], true))}</b>`;
      for (const se of o.series) h += row(se.name, se.values[k] === null ? "—" : (o.fmtY ? o.fmtY(se.values[k]) : fmt(se.values[k])));
      if (o.band) h += row(o.bandName || "Baseline", o.band[k] === null ? "—" : (o.fmtY ? o.fmtY(o.band[k]) : fmt(o.band[k])));
      if (o.extra) h += o.extra(k);
      showTip(ev, h);
    });
    hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
  }
  // ---------------------------------------------------------- horizontal bars
  function barsH(host, items, o = {}) {
    const bh = 18, gap = 8, lw = o.labelW || 130;
    const F = frame(host, items.length * (bh + gap) + 12, { l: lw, r: 56, t: 6, b: 6 });
    const { s, m, iw } = F;
    const max = Math.max(...items.map((d) => d.value), 1e-9);
    items.forEach((d, i) => {
      const y = m.t + i * (bh + gap), w = Math.max(1, (d.value / max) * iw);
      svg("text", { x: m.l - 8, y: y + bh / 2 + 4, "text-anchor": "end" }, s).textContent = d.label;
      const r = Math.min(4, w / 2);
      svg("path", { d: `M${m.l},${y} h${w - r} a${r},${r} 0 0 1 ${r},${r} v${bh - 2 * r} a${r},${r} 0 0 1 -${r},${r} h-${w - r} Z`, fill: d.color || "var(--s1)" }, s);
      svg("text", { x: m.l + w + 6, y: y + bh / 2 + 4 }, s).textContent = o.fmt ? o.fmt(d.value) : compact(d.value);
      const hit = svg("rect", { x: 0, y: y - gap / 2, width: F.W, height: bh + gap, fill: "transparent" }, s);
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(d.label)}</b>${row(o.unit || "Value", o.fmt ? o.fmt(d.value) : fmt(d.value))}${d.tip || ""}`));
      hit.addEventListener("mouseleave", hideTip);
    });
  }
  // ---------------------------------------------------------------- columns
  function columns(host, items, o = {}) {
    const F = frame(host, o.height || 200);
    const { s, m, iw, ih } = F;
    const max = Math.max(...items.map((d) => d.value), 1);
    const Y = lin(0, max * 1.08, m.t + ih, m.t);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(0, max * 1.08, 4)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = compact(t);
    }
    const slot = iw / items.length, bw = Math.min(24, slot - 2);
    // label every k-th column so that the widest label (≈6.5 px per char at 11 px) never collides
    const widest = Math.max(...items.map((d) => String(d.label).length)) * 6.5 + 6;
    const every = Math.max(1, Math.ceil(widest / slot));
    items.forEach((d, i) => {
      const x = m.l + i * slot + (slot - bw) / 2, y = Y(d.value), h = m.t + ih - y, r = Math.min(4, h / 2, bw / 2);
      if (h > 0) svg("path", { d: `M${x},${m.t + ih} v-${h - r} a${r},${r} 0 0 1 ${r},-${r} h${bw - 2 * r} a${r},${r} 0 0 1 ${r},${r} v${h - r} Z`, fill: "var(--s1)" }, s);
      if (i % every === 0) svg("text", { x: x + bw / 2, y: F.H - 8, "text-anchor": "middle" }, s).textContent = d.label;
      const hit = svg("rect", { x: m.l + i * slot, y: m.t, width: slot, height: ih, fill: "transparent" }, s);
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(o.xName || "")} ${esc(d.label)}</b>${row(o.unit || "Count", fmt(d.value, 0))}`));
      hit.addEventListener("mouseleave", hideTip);
    });
    svg("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, stroke: "var(--axis)" }, s);
  }
  // ------------------------------------------------------------ segmented bar
  function segBar(host, parts) {
    host.innerHTML = "";
    const tot = parts.reduce((a, p) => a + p.value, 0) || 1;
    const lg = document.createElement("div");
    lg.className = "legend";
    lg.innerHTML = parts.map((p) => `<span><i style="background:${p.color}"></i>${esc(p.label)} · ${pct(p.value / tot)}</span>`).join("");
    host.appendChild(lg);
    const F = { W: Math.max(280, host.clientWidth || 500) };
    const s = svg("svg", { viewBox: `0 0 ${F.W} 26`, width: "100%", height: 26 }, host);
    let x = 0;
    parts.forEach((p, i) => {
      const w = (p.value / tot) * F.W;
      if (w <= 0) return;
      const r = svg("rect", { x: x + (i ? 1 : 0), y: 2, width: Math.max(0, w - (i ? 2 : 1)), height: 22, rx: 4, fill: p.color }, s);
      r.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(p.label)}</b>${row("Count", fmt(p.value, 0))}${row("Share", pct(p.value / tot, 1))}`));
      r.addEventListener("mouseleave", hideTip);
      x += w;
    });
  }
  // ---------------------------------------------------------- dot plot ± CI
  function dotCI(host, items, o = {}) {
    const rh = 22, lw = o.labelW || 190;
    const F = frame(host, items.length * rh + 40, { l: lw, r: 20, t: 8, b: 28 });
    const { s, m, iw, ih } = F;
    const lo = Math.min(o.min ?? 0, ...items.map((d) => d.v - 1.96 * (d.se || 0))), hi = Math.max(o.max ?? 0, ...items.map((d) => d.v + 1.96 * (d.se || 0)));
    const X = lin(lo - 0.5, hi + 0.5, m.l, m.l + iw);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(lo - 0.5, hi + 0.5, 6)) {
      svg("line", { x1: X(t), x2: X(t), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(t), y: F.H - 10, "text-anchor": "middle" }, s).textContent = fmtS(t, 0) + (o.unit || "");
    }
    if (o.zero !== false) svg("line", { x1: X(0), x2: X(0), y1: m.t, y2: m.t + ih, stroke: "var(--ink-2)", "stroke-width": 1 }, s);
    items.forEach((d, i) => {
      const y = m.t + i * rh + rh / 2;
      svg("text", { x: m.l - 8, y: y + 4, "text-anchor": "end" }, s).textContent = d.label.length > 28 ? d.label.slice(0, 27) + "…" : d.label;
      if (d.se) svg("line", { x1: X(d.v - 1.96 * d.se), x2: X(d.v + 1.96 * d.se), y1: y, y2: y, stroke: d.color || "var(--s1)", "stroke-width": 2, opacity: 0.45, "stroke-linecap": "round" }, s);
      svg("circle", { cx: X(d.v), cy: y, r: 4.5, fill: d.color || "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }, s);
      const hit = svg("rect", { x: 0, y: y - rh / 2, width: F.W, height: rh, fill: "transparent", style: d.pk ? "cursor:pointer" : "" }, s);
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(d.label)}</b>${row(o.name || "Index", fmtS(d.v, 1) + " dB")}${d.se ? row("95% interval", `${fmtS(d.v - 1.96 * d.se, 1)} … ${fmtS(d.v + 1.96 * d.se, 1)}`) : ""}${d.tip || ""}`));
      hit.addEventListener("mouseleave", hideTip);
      if (d.pk) hit.addEventListener("click", () => openNode(d.pk));
    });
  }
  // --------------------------------------------------------------- dumbbell
  function dumbbell(host, items, o) {
    const rh = 22, lw = 190;
    const F = frame(host, items.length * rh + 40, { l: lw, r: 20, t: 8, b: 28 });
    const { s, m, iw, ih } = F;
    const vals = items.flatMap((d) => [d.a, d.b]);
    const X = lin(Math.min(...vals) - 1, Math.max(...vals) + 1, m.l, m.l + iw);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(Math.min(...vals) - 1, Math.max(...vals) + 1, 6)) {
      svg("line", { x1: X(t), x2: X(t), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(t), y: F.H - 10, "text-anchor": "middle" }, s).textContent = fmt(t, 0) + " dB";
    }
    items.forEach((d, i) => {
      const y = m.t + i * rh + rh / 2;
      svg("text", { x: m.l - 8, y: y + 4, "text-anchor": "end" }, s).textContent = d.label.length > 28 ? d.label.slice(0, 27) + "…" : d.label;
      svg("line", { x1: X(d.a), x2: X(d.b), y1: y, y2: y, stroke: "var(--axis)", "stroke-width": 2 }, s);
      svg("circle", { cx: X(d.a), cy: y, r: 4.5, fill: "var(--s2)", stroke: "var(--surface)", "stroke-width": 2 }, s);
      svg("circle", { cx: X(d.b), cy: y, r: 4.5, fill: "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }, s);
      const hit = svg("rect", { x: 0, y: y - rh / 2, width: F.W, height: rh, fill: "transparent", style: "cursor:pointer" }, s);
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(d.label)}</b>${row(o.aName, fmt(d.a, 1) + " dB")}${row(o.bName, fmt(d.b, 1) + " dB")}${d.tip || ""}`));
      hit.addEventListener("mouseleave", hideTip);
      hit.addEventListener("click", () => openNode(d.pk));
    });
  }
  // ------------------------------------------------------------------ scatter
  function scatter(host, pts, model) {
    const F = frame(host, 300, { l: 44, r: 30, t: 10, b: 30 });
    const { s, m, iw, ih } = F;
    const lx = (d) => Math.log10(Math.max(d, 0.3));
    const xs = pts.map((p) => lx(p[0])), ys = pts.map((p) => p[1]);
    const X = lin(Math.min(...xs, -0.5), Math.max(...xs, 2), m.l, m.l + iw);
    const y0 = Math.min(...ys, -15), y1 = Math.max(...ys, 15);
    const Y = lin(y0, y1, m.t + ih, m.t);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(y0, y1, 5)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = fmt(t, 0);
    }
    for (const d of [0.5, 1, 2, 5, 10, 20, 50, 100]) {
      if (lx(d) < Math.min(...xs, -0.5) || lx(d) > Math.max(...xs, 2)) continue;
      svg("line", { x1: X(lx(d)), x2: X(lx(d)), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(lx(d)), y: F.H - 10, "text-anchor": "middle" }, s).textContent = d + " km";
    }
    if (D.meta.radio.snr_floor !== undefined) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(D.meta.radio.snr_floor), y2: Y(D.meta.radio.snr_floor), stroke: "var(--critical)", "stroke-width": 1 }, s);
      svg("text", { x: m.l + iw - 4, y: Y(D.meta.radio.snr_floor) - 4, "text-anchor": "end" }, s).textContent = `SF${D.meta.radio.sf} demod floor`;
    }
    pts.forEach((p) => {
      const c = svg("circle", { cx: X(lx(p[0])), cy: Y(p[1]), r: 4, fill: p[3] ? "var(--s2)" : "var(--s1)", opacity: 0.55, stroke: "var(--surface)", "stroke-width": 1 }, s);
      c.addEventListener("mousemove", (ev) => showTip(ev, `${row("Distance", fmt(p[0], 1) + " km")}${row("Median SNR", fmt(p[1], 1) + " dB")}${row("Samples", p[2])}${row("Kind", p[3] ? "repeater-measured" : "observer")}`));
      c.addEventListener("mouseleave", hideTip);
    });
    if (model && model.ok) {
      const a = Math.min(...xs, -0.5), b = Math.max(...xs, 2);
      const f = (x) => model.mu + model.beta * (x - model.xbar);
      svg("line", { x1: X(a), y1: Y(f(a)), x2: X(b), y2: Y(f(b)), stroke: "var(--ink)", "stroke-width": 2 }, s);
    }
  }
  // ------------------------------------------------------------ grouped bars
  function grouped(host, items, names) {
    const rh = 34, lw = 190;
    const F = frame(host, items.length * rh + 34, { l: lw, r: 50, t: 6, b: 26 });
    const { s, m, iw, ih } = F;
    const max = Math.max(0.5, ...items.flatMap((d) => [Math.abs(d.a || 0), Math.abs(d.b || 0)]));
    const X = lin(0, max * 1.1, m.l, m.l + iw);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(0, max * 1.1, 5)) {
      svg("line", { x1: X(t), x2: X(t), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(t), y: F.H - 8, "text-anchor": "middle" }, s).textContent = fmt(t, 1) + " dB";
    }
    items.forEach((d, i) => {
      const y = m.t + i * rh + 4;
      svg("text", { x: m.l - 8, y: y + 15, "text-anchor": "end" }, s).textContent = d.label.length > 28 ? d.label.slice(0, 27) + "…" : d.label;
      [["a", "var(--s2)", 0], ["b", "var(--s1)", 13]].forEach(([k, c, off]) => {
        const v = Math.abs(d[k] || 0), w = Math.max(1, X(v) - m.l), r = Math.min(4, w / 2);
        svg("path", { d: `M${m.l},${y + off} h${w - r} a${r},${r} 0 0 1 ${r},${r} v${11 - 2 * r} a${r},${r} 0 0 1 -${r},${r} h-${w - r} Z`, fill: c }, s);
      });
      const hit = svg("rect", { x: 0, y: y - 2, width: F.W, height: rh, fill: "transparent" }, s);
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>Without ${esc(d.label)}</b>${row(names[0], fmtS(d.a, 2) + " dB")}${row(names[1], fmtS(d.b, 2) + " dB")}${d.tip || ""}`));
      hit.addEventListener("mouseleave", hideTip);
    });
  }
  function sparkline(vals, w = 90, h = 22) {
    const max = Math.max(...vals, 1);
    const pts = vals.map((v, i) => `${(i / (vals.length - 1 || 1)) * (w - 4) + 2},${h - 2 - (v / max) * (h - 4)}`).join(" ");
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="var(--s1)" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
  }
  // -------------------------------------------------------------- sortable table
  function table(host, cols, rows, o = {}) {
    host.innerHTML = "";
    const t = document.createElement("table");
    t.className = "data";
    const thead = t.createTHead().insertRow();
    let sortK = o.sort || null, dir = o.dir || -1;
    cols.forEach((c) => {
      const th = document.createElement("th");
      th.textContent = c.name;
      if (c.num) th.className = "num";
      if (c.title) th.title = c.title;
      th.addEventListener("click", () => { dir = sortK === c.key ? -dir : -1; sortK = c.key; draw(); });
      thead.appendChild(th);
    });
    const tb = t.createTBody();
    function draw() {
      [...thead.children].forEach((th, i) => { th.classList.toggle("asc", cols[i].key === sortK && dir > 0); th.classList.toggle("desc", cols[i].key === sortK && dir < 0); });
      const col = cols.find((c) => c.key === sortK);
      const rs = rows.slice();
      if (col) {
        const val = col.sortv || ((r) => r[col.key]);
        rs.sort((a, b) => { const x = val(a), y = val(b); if (x === y) return 0; if (x === null || x === undefined) return 1; if (y === null || y === undefined) return -1; return (x < y ? -1 : 1) * dir; });
      }
      tb.innerHTML = rs.map((r) => `<tr data-k="${esc(r[o.key || "pk"] || "")}">${cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.html ? c.html(r) : esc(r[c.key] ?? "—")}</td>`).join("")}</tr>`).join("");
    }
    draw();
    if (o.onClick) tb.onclick = (ev) => { const tr = ev.target.closest("tr"); if (tr) o.onClick(tr.dataset.k); };
    const box = document.createElement("div");
    box.className = "tscroll";
    box.appendChild(t);
    host.appendChild(box);
    return { setRows: (r) => { rows = r; draw(); } };
  }
  // ===================================================================== hero
  function hero() {
    const sc = D.score;
    const v = sc.value;
    const state = v >= 75 ? ["Healthy", "--good"] : v >= 55 ? ["Degraded", "--warning"] : v >= 35 ? ["Impaired", "--serious"] : ["Critical", "--critical"];
    const dlt = sc.prev !== null && sc.prev !== undefined ? v - sc.prev : null;
    $("#score").innerHTML = `
      <div class="label">Composite health · ${esc(D.meta.region.name)}</div>
      <div class="value">${fmt(v, 1)}<small> / 100</small></div>
      <div class="ci">90% interval ${fmt(sc.ci[0], 1)} – ${fmt(sc.ci[1], 1)}
        ${dlt === null ? "" : `· <span class="${dlt > 0.05 ? "delta-up" : dlt < -0.05 ? "delta-down" : "delta-flat"}">${dlt > 0 ? "▲" : dlt < 0 ? "▼" : "■"} ${fmtS(dlt, 1)} vs previous run</span>`}</div>
      <div class="state"><span class="dot" style="background:var(${state[1]})"></span>${state[0]}</div>`;
    const box = $("#pillars");
    box.innerHTML = "";
    for (const p of sc.pillars) {
      const d = document.createElement("div");
      d.className = "pillar";
      d.innerHTML = `<div class="pname">${esc(p.name)}<small>weight ${p.weight}%${p.ci ? ` · 90% CI ${fmt(p.ci[0], 0)}–${fmt(p.ci[1], 0)}` : ""}</small></div><div class="m"></div><div class="pval">${fmt(p.value, 0)}</div>`;
      const det = document.createElement("div");
      det.className = "pillar-detail";
      det.textContent = p.detail;
      box.appendChild(d);
      box.appendChild(det);
      d.addEventListener("click", () => d.classList.toggle("open"));
      const host = d.querySelector(".m");
      const W = 300, s = svg("svg", { viewBox: `0 0 ${W} 18`, width: "100%", height: 18, preserveAspectRatio: "none" }, host);
      svg("rect", { x: 0, y: 5, width: W, height: 8, rx: 4, fill: "var(--s1-wash)" }, s);
      svg("rect", { x: 0, y: 5, width: Math.max(4, (W * (p.value || 0)) / 100), height: 8, rx: 4, fill: "var(--s1)" }, s);
      if (p.ci) svg("line", { x1: (W * p.ci[0]) / 100, x2: (W * p.ci[1]) / 100, y1: 9, y2: 9, stroke: "var(--ink)", "stroke-width": 2, opacity: 0.55 }, s);
    }
  }
  function kpis() {
    const reg = D.nodes.filter((n) => n.region);
    const up = reg.filter((n) => n.status === "up").length;
    const svc = reg.filter((n) => n.basis !== "none").length;
    const t = D.traffic, q = D.quality, c = D.meta.counts;
    const rel = t.series.region_relays.reduce((a, b) => a + b, 0);
    const k = [
      ["Repeaters up", `${up} / ${svc}`, `${reg.length - svc} retired · ${reg.filter((n) => n.status === "uncertain").length} uncertain`],
      ["Packets analysed", compact(c.packets), `${compact(c.observations)} observations · ${D.meta.window_h} h`],
      ["Regional relays", compact(rel), `${fmt(t.last3h_region_relays, 0)} in the last 3 h`],
      ["Hops resolved ≥90%", pct(q.share_confident), `mean posterior ${fmt(q.mean_posterior, 2)}`],
      ["Observers", `${c.observers}`, `${c.region_observers} inside the region`],
      ["Identities from own adverts", pct((c.region_relays_identity.advert || 0) / Math.max(1, c.region_relays)), "Ed25519-verified locally"],
    ];
    $("#kpis").innerHTML = k.map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div><div class="n">${esc(n)}</div></div>`).join("");
  }
  // ================================================================ overview
  function overview() {
    const sev = { critical: ["--critical", "!"], warning: ["--warning", "!"], info: ["--s1", "i"], good: ["--good", "✓"] };
    $("#insights").innerHTML = D.insights.map((i) => `<li><span class="ic ${i.severity}" style="background:var(${sev[i.severity][0]})">${sev[i.severity][1]}</span><div><b>${esc(i.title)}</b><span>${esc(i.detail)}</span>${i.nodes && i.nodes.length ? `<div style="margin-top:4px">${i.nodes.slice(0, 8).map((pk) => `<a class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</a>`).join(" ")}</div>` : ""}</div></li>`).join("") || "<li>No notable event.</li>";
    $("#insights").onclick = ((e) => { const a = e.target.closest("a.nlink"); if (a) openNode(a.dataset.pk); });
    const reg = D.nodes.filter((n) => n.region);
    const counts = {};
    reg.forEach((n) => (counts[n.status] = (counts[n.status] || 0) + 1));
    segBar($("#status-bar"), ["up", "uncertain", "idle", "likely-down", "down", "retired"].filter((k) => counts[k]).map((k) => ({ label: st(k).label, value: counts[k], color: `var(${st(k).color})` })));
    const h = D.score.history || [];
    if (h.length >= 2) {
      lineChart($("#history"), {
        x: h.map((r) => r.ts), series: [{ name: "Composite", values: h.map((r) => r.score), color: "var(--s1)", area: true }],
        fmtX: (t, long) => new Date(t * 1000).toLocaleString("en-GB", long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }),
        yMin: 0, yMaxFixed: 100, fmtY: (v) => fmt(v, 0), height: 200,
        extra: (k) => Object.entries(h[k].pillars || {}).map(([pk, pv]) => row(pk, fmt(pv, 0))).join(""),
      });
    } else $("#history").innerHTML = `<p class="muted">History appears after the second run (${h.length} so far).</p>`;
  }
  // =============================================================== repeaters
  let repTable;
  function repeaters() {
    const cols = [
      { key: "name", name: "Repeater", html: (r) => `<b>${esc(r.name)}</b>${r.articulation ? '<span class="tag" title="cut vertex: its failure isolates part of the mesh">cut</span>' : ""}${r.id_source && r.id_source.startsWith("seed") ? '<span class="tag" title="identity from the analyzer directory, no advert decoded yet">seed</span>' : ""}<div class="mono">${esc(r.pk.slice(0, 10))}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "status", name: "Status", html: (r) => pill(r.status), sortv: (r) => r.p_alive },
      { key: "p_alive", name: "P(alive)", num: true, html: (r) => fmt(r.p_alive, 2), title: "Posterior probability the repeater is working, from its own burstiness and the activity of the observers that usually hear it" },
      { key: "gap_h", name: "Last evidence", num: true, html: (r) => ago(r.gap_h) },
      { key: "relays_24h", name: "Relays 24 h", html: (r) => `<div style="display:flex;gap:8px;align-items:center;justify-content:flex-end">${sparkline(r.spark)}<span style="min-width:44px;text-align:right">${compact(r.relays_24h)}</span></div>`, num: true },
      { key: "relays_1h", name: "1 h", num: true, html: (r) => fmt(r.relays_1h, 0) },
      { key: "observers", name: "Seen by", num: true, title: "Distinct observers that captured its relays" },
      { key: "ref_margin", name: "Margin @5 km", num: true, html: (r) => (r.ref_margin === null ? "—" : fmt(r.ref_margin, 1) + " dB"), title: "Debiased expected SNR margin over the demod floor for an average receiver 5 km away" },
      { key: "naive_snr", name: "Observer SNR", num: true, html: (r) => (r.naive_snr === null ? "—" : fmt(r.naive_snr, 1) + " dB"), title: "Median SNR at the observers that heard it directly — what an analyzer shows" },
      { key: "degree", name: "Links", num: true },
      { key: "betweenness", name: "Centrality", num: true, html: (r) => fmt(r.betweenness * 100, 1) },
      { key: "duty_1h", name: "TX duty 1 h", num: true, html: (r) => pct(r.duty_1h, 2), title: "Observed lower bound of transmit airtime share" },
      { key: "clock", name: "Clock", html: (r) => clockCell(r.clock), sortv: (r) => (r.clock ? ["ok", "drift", "reset", "wrong", "unset"].indexOf(r.clock.category) * 1e10 + Math.abs(r.clock.offset_s) : -1), title: "From the time signed in its adverts over the last 7 days (observer clocks calibrated). Hover for the detail." },
    ];
    const statuses = ["up", "uncertain", "idle", "likely-down", "down", "retired"];
    const active = new Set(statuses);
    let q = "", scope = "region";
    const chips = $("#rep-chips");
    chips.innerHTML = statuses.map((s) => `<button class="chip" aria-pressed="true" data-s="${s}"><span class="dot" style="background:var(${st(s).color})"></span>${st(s).label}</button>`).join("");
    const rows = () => D.nodes.filter((n) => (scope === "all" || n.region) && active.has(n.status) && (!q || n.name.toLowerCase().includes(q) || n.pk.startsWith(q)) && true);
    repTable = table($("#rep-table"), cols, rows(), { sort: "importance", onClick: openNode });
    repTable.setRows(rows().sort((a, b) => b.importance - a.importance));
    chips.onclick = ((e) => { const b = e.target.closest(".chip"); if (!b) return; const s = b.dataset.s; active.has(s) ? active.delete(s) : active.add(s); b.setAttribute("aria-pressed", active.has(s)); repTable.setRows(rows()); });
    $("#rep-q").oninput = ((e) => { q = e.target.value.trim().toLowerCase(); repTable.setRows(rows()); });
    $("#rep-scope").onchange = ((e) => { scope = e.target.value; repTable.setRows(rows()); });
  }
  // clock: category from the whole advert series (clock.py), offset = signed time − reception (+ = ahead)
  const CLOCK = {
    ok: { label: "ok", color: "--good" }, drift: { label: "drift", color: "--warning" }, wrong: { label: "wrong", color: "--serious" },
    reset: { label: "reset at reboot", color: "--idle" }, unset: { label: "never set", color: "--critical" },
  };
  function fmtOffset(s) {
    if (s === null || s === undefined) return "—";
    const a = Math.abs(s), side = s > 0 ? "ahead" : "behind";
    if (a >= 365 * 86400) return `${fmt(a / 86400 / 365, 1)} y ${side}`;
    if (a >= 2 * 86400) return `${fmt(a / 86400, 0)} d ${side}`;
    if (a >= 3600) return `${fmt(a / 3600, 0)} h ${side}`;
    if (a >= 60) return `${fmt(a / 60, 0)} min ${side}`;
    return `${fmt(a, 0)} s ${side}`;
  }
  function clockTitle(c) {
    if (c.category === "reset") return `Rebooted and the clock restarted at the firmware's default date; it was ${fmtOffset(c.good_before)} before the reboot. Usually set again soon.`;
    if (c.category === "unset") return `Clock never set since boot (${fmtOffset(c.offset_s)})${c.uptime_h !== null && c.uptime_h !== undefined ? `; up ${ago(c.uptime_h)} at its last advert` : ""}.`;
    return `Median of its last adverts: ${fmtOffset(c.offset_s)}${c.drift_s_day !== null && c.drift_s_day !== undefined ? ` · drift ${fmtS(c.drift_s_day, 1)} s/day` : ""}`;
  }
  function clockCell(c) {
    if (!c) return '<span class="muted" title="No signed advert in the last 7 days">—</span>';
    const k = CLOCK[c.category] || { label: c.category, color: "--idle" };
    const txt = c.category === "ok" ? "ok" : c.category === "drift" || c.category === "wrong" ? fmtOffset(c.offset_s) : k.label;
    const reb = c.reboots >= 2 ? ` <span class="tag" title="reboots seen this week through clock resets">${c.reboots}× reboot</span>` : "";
    if (c.category === "ok") return `<span class="muted" title="${esc(clockTitle(c))}">ok</span>${reb}`;
    return `<span class="pill" title="${esc(clockTitle(c))}"><span class="dot" style="background:var(${k.color})"></span>${esc(txt)}</span>${reb}`;
  }
  // ===================================================================== map
  let LMAP = null;
  const cssv = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
  const isDark = () => (document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
  function shapeSvg(shape, col, ring) {
    // status is carried by shape as well as colour (colour-blind safe), drawn in a 16 px box
    const c = 8;
    let m;
    if (shape === "diamond") m = `<rect x="3.5" y="3.5" width="9" height="9" transform="rotate(45 8 8)" fill="${col}" stroke="${cssv("--surface")}" stroke-width="1.5"/>`;
    else if (shape === "tri") m = `<path d="M2.5,4 L13.5,4 L8,13.5 Z" fill="${col}" stroke="${cssv("--surface")}" stroke-width="1.5"/>`;
    else if (shape === "cross") m = `<path d="M3.5,3.5 L12.5,12.5 M12.5,3.5 L3.5,12.5" stroke="${col}" stroke-width="3" stroke-linecap="round"/>`;
    else if (shape === "ring") m = `<circle cx="${c}" cy="${c}" r="4.5" fill="${cssv("--surface")}" stroke="${col}" stroke-width="2.2"/>`;
    else if (shape === "small") m = `<circle cx="${c}" cy="${c}" r="3" fill="${cssv("--surface")}" stroke="${col}" stroke-width="1.4"/>`;
    else m = `<circle cx="${c}" cy="${c}" r="5" fill="${col}" stroke="${cssv("--surface")}" stroke-width="1.5"/>`;
    const r = ring ? `<circle cx="${c}" cy="${c}" r="7.2" fill="none" stroke="${cssv("--ink")}" stroke-width="1.2"/>` : "";
    return `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">${r}${m}</svg>`;
  }
  function mapView() {
    const host = $("#mapview");
    if (LMAP) { LMAP.remove(); LMAP = null; }
    host.innerHTML = "";
    if (!window.L) { host.innerHTML = '<p class="cap" style="padding:16px">The map library did not load.</p>'; return; }
    const located = D.nodes.filter((n) => n.lat !== null && n.lon !== null && Math.abs(n.lat) > 0.01);
    const pos = new Map(located.map((n) => [n.pk, [n.lat, n.lon]]));
    const map = L.map(host, { zoomSnap: 1, attributionControl: true });   // integer zooms keep OSM tiles crisp
    LMAP = map;
    host.classList.toggle("dark", isDark());   // tiles are muted by a CSS filter, inverted in dark mode
    // OpenStreetMap's tile servers require a Referer: they work once the page is served over http(s)
    // (GitHub Pages, python3 -m http.server) and refuse pages opened straight from disk.
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
    if (location.protocol === "file:") {
      const note = L.control({ position: "bottomleft" });
      note.onAdd = () => { const d = L.DomUtil.create("div", "mi-filenote"); d.textContent = "Background map hidden: OpenStreetMap tiles need the page served over http(s), e.g. python3 -m http.server -d site"; return d; };
      note.addTo(map);
    }
    const reg = D.meta.region;
    L.circle([reg.lat, reg.lon], { radius: reg.radius_km * 1000, color: cssv("--s1"), weight: 1.2, dashArray: "4 4", fillColor: cssv("--s1"), fillOpacity: 0.05, interactive: false }).addTo(map);
    // links: thin, weighted by packets; bridges on top in the accent colour
    const maxW = Math.max(...D.edges.map((e) => e.w), 1);
    const edges = [...D.edges].sort((x, y) => (x.bridge === y.bridge ? 0 : x.bridge ? 1 : -1));
    const fit = [];
    for (const e of edges) {
      const a = pos.get(e.a), b = pos.get(e.b);
      if (!a || !b) continue;
      const line = L.polyline([a, b], { color: e.bridge ? cssv("--s2") : cssv("--ink-2"), weight: 0.8 + 3 * Math.log1p(e.w) / Math.log1p(maxW), opacity: e.bridge ? 0.95 : 0.4 }).addTo(map);
      line.bindTooltip(`<b>${esc(nameOf(e.a))} ↔ ${esc(nameOf(e.b))}</b>${row("Packets over link", fmt(e.w, 0))}${row("Distance", fmt(e.d, 1) + " km")}${row("Measured SNR →", e.snr_ab === null ? "—" : fmt(e.snr_ab, 1) + " dB")}${row("Measured SNR ←", e.snr_ba === null ? "—" : fmt(e.snr_ba, 1) + " dB")}${row("Model, weakest way", e.pred_min === null ? "—" : fmt(e.pred_min, 1) + " dB")}${e.bridge ? row("Bridge", "only link holding a part of the mesh") : ""}${row("Last used", ago(e.last_h))}`, { sticky: true, className: "mi-tip" });
      line.on("mouseover", () => line.setStyle({ opacity: 1, color: e.bridge ? cssv("--s2") : cssv("--s1") }));
      line.on("mouseout", () => line.setStyle({ opacity: e.bridge ? 0.95 : 0.4, color: e.bridge ? cssv("--s2") : cssv("--ink-2") }));
      fit.push(a, b);
    }
    // nodes: regional ones by status shape, the rest as small rings
    for (const n of [...located].sort((x, y) => Number(x.region) - Number(y.region))) {
      const big = n.region;
      const shape = big ? st(n.status).shape : "small";
      const col = big ? cssv(st(n.status).color) : cssv("--ink-2");
      const icon = L.divIcon({ className: "mi-node", html: shapeSvg(shape, col, n.articulation && big), iconSize: [16, 16], iconAnchor: [8, 8] });
      const mk = L.marker(pos.get(n.pk), { icon, keyboard: false, riseOnHover: true, zIndexOffset: big ? 1000 : 0 }).addTo(map);
      mk.bindTooltip(`<b>${esc(n.name)}</b>${row("Status", esc(st(n.status).label))}${row("P(alive)", fmt(n.p_alive, 2))}${row("Last evidence", ago(n.gap_h))}${row("Relays 24 h", compact(n.relays_24h))}${row("Links", n.degree)}${n.articulation ? row("Cut vertex", n.cuts_off.length + " node(s) depend on it") : ""}`, { className: "mi-tip", direction: "top", offset: [0, -8] });
      mk.on("click", () => openNode(n.pk));
      if (big) fit.push(pos.get(n.pk));
    }
    for (const o of D.observers) {
      if (o.lat === null || o.lon === null || NODES.has(o.id)) continue;
      const icon = L.divIcon({ className: "mi-node", html: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="1.5" y="1.5" width="9" height="9" fill="${cssv("--surface")}" stroke="${cssv("--s3")}" stroke-width="2"/></svg>`, iconSize: [12, 12], iconAnchor: [6, 6] });
      L.marker([o.lat, o.lon], { icon, keyboard: false }).addTo(map)
        .bindTooltip(`<b>${esc(o.name)}</b>${row("Observer", esc(o.iata || ""))}${row("Observations", compact(o.observations))}`, { className: "mi-tip", direction: "top", offset: [0, -6] });
    }
    // initial view: the region and every link that touches it
    const home = fit.length ? L.latLngBounds(fit) : L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2600);
    const goHome = () => map.fitBounds(home, { padding: [24, 24], maxZoom: 13 });
    const goRegion = () => map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2300), { padding: [10, 10] });
    goRegion();   // the dashboard is about the region: start there, "Whole graph" shows where its links go
    $("#map-reset").onclick = goHome;
    $("#map-region").onclick = goRegion;
    // resilience list
    const imp = Object.entries(D.resilience.impact).sort((a, b) => b[1].length - a[1].length);
    $("#cuts").innerHTML = imp.length ? imp.map(([a, cut]) => `<li><span class="ic warning" style="background:var(--warning)">!</span><div><b><a class="nlink" data-pk="${esc(a)}">${esc(nameOf(a))}</a></b><span>If it fails, ${cut.length} node(s) are cut off: ${cut.slice(0, 10).map((pk) => esc(nameOf(pk))).join(", ")}${cut.length > 10 ? "…" : ""}</span></div></li>`).join("") : "<li>No single point of failure among live regional repeaters.</li>";
    $("#cuts").onclick = ((e) => { const a = e.target.closest("a.nlink"); if (a) openNode(a.dataset.pk); });
  }
  // ================================================================== signal
  function signalView() {
    const m = D.signal.model;
    const sk = D.signal.samples_by_kind || {};
    $("#sig-kpis").innerHTML = [
      ["Links in the model", fmt(m.n_links, 0), `${fmt(D.signal.links_by_kind.obs || 0, 0)} observer · ${fmt(D.signal.links_by_kind.discover || 0, 0)} discovery · ${fmt(D.signal.links_by_kind.trace || 0, 0)} trace`],
      ["Repeater-measured samples", fmt((sk.discover || 0) + (sk.trace || 0), 0), "SNR written by repeaters into DISCOVER_RESP / TRACE packets"],
      ["Explained variance", m.ok ? pct(m.r2) : "—", `residual σ ${fmt(m.sigma, 1)} dB`],
      ["Distance slope", m.ok ? fmt(m.beta, 1) + " dB/decade" : "—", "flattened by survivorship: links below the floor are never decoded"],
    ].map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div><div class="n">${esc(n)}</div></div>`).join("");
    const reg = D.nodes.filter((n) => n.region);
    const fl = D.meta.radio.snr_floor;
    const db = reg.filter((n) => n.naive_snr !== null && n.ref_margin !== null && n.naive_n >= 3)
      .map((n) => ({ pk: n.pk, label: n.name, a: n.naive_snr - fl, b: n.ref_margin, tip: row("Observer bias", fmtS(n.observer_bias, 1) + " dB") + row("Samples", n.naive_n) }))
      .sort((x, y) => y.b - x.b);
    if (db.length) dumbbell($("#sig-dumbbell"), db, { aName: "Margin at observers (naive)", bName: "Debiased margin @5 km" });
    else $("#sig-dumbbell").innerHTML = '<p class="muted">Not enough data.</p>';
    const obs = D.observers.filter((o) => o.rx_index !== null).sort((a, b) => b.rx_index - a.rx_index).slice(0, 30)
      .map((o) => ({ label: o.name + (o.region ? " ●" : ""), v: o.rx_index, se: o.rx_se, tip: row("Median SNR it reports", fmt(o.median_snr, 1) + " dB") + row("Observations", compact(o.observations)) }));
    if (obs.length) dotCI($("#sig-obs"), obs, { name: "Receiver bias", unit: " dB" });
    const tx = reg.filter((n) => n.tx_index !== null && n.tx_links >= 1).sort((a, b) => b.tx_index - a.tx_index)
      .map((n) => ({ pk: n.pk, label: n.name, v: n.tx_index, se: n.tx_se, tip: row("Links", n.tx_links) }));
    if (tx.length) dotCI($("#sig-tx"), tx, { name: "Transmit index", unit: " dB" });
    else $("#sig-tx").innerHTML = '<p class="muted">Not enough data.</p>';
    if (D.signal.scatter.length) scatter($("#sig-scatter"), D.signal.scatter, m);
    const loo = (D.signal.loo.items || []).filter((x) => x.naive_snr_delta !== null || x.rf_delta_db !== null);
    if (loo.length) grouped($("#sig-loo"), loo.map((x) => ({ label: x.name || x.observer.slice(0, 8), a: x.naive_snr_delta, b: x.rf_delta_db, tip: row("Repeaters losing 'up'", x.repeaters_degraded) + row("Liveness pillar Δ", fmtS(x.liveness_delta, 1)) })), ["Naive observer-SNR median", "Debiased margin (weighted median)"]);
  }
  // ================================================================= traffic
  function trafficView() {
    const t = D.traffic;
    const fx = (ts, long) => new Date(ts * 1000).toLocaleString("en-GB", long ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
    const base = t.baseline_region_relays && t.baseline_region_relays.some((v) => v !== null) ? t.baseline_region_relays : null;
    lineChart($("#tr-relays"), { x: t.hours, series: [{ name: "Regional relays", values: t.series.region_relays, color: "var(--s1)", area: true }], band: base, bandName: "Same hour, previous days", fmtX: fx });
    $("#tr-relays-legend").innerHTML = base ? '<span><i style="background:var(--s1)"></i>This window</span><span><i style="background:var(--ink-2)"></i>Median of the same hour on previous days (dashed)</span>' : "";
    lineChart($("#tr-air"), { x: t.hours, series: [{ name: "Airtime", values: t.series.region_airtime_s, color: "var(--s1)", area: true }], fmtX: fx, fmtY: (v) => fmt(v, 0) + " s", height: 180 });
    lineChart($("#tr-net"), { x: t.hours, series: [{ name: "Unique packets", values: t.series.network_packets, color: "var(--s1)", area: true }], fmtX: fx, height: 180 });
    barsH($("#tr-types"), Object.entries(t.type_mix).map(([k, v]) => ({ label: k, value: v })), { unit: "Packets" });
    columns($("#tr-hops"), Object.entries(t.hops_hist).map(([k, v]) => ({ label: k === "20" ? "20+" : k, value: v })), { xName: "Hops", unit: "Floods" });
    const hs = t.hash_size_mix;
    segBar($("#tr-hash"), [["1", "1-byte path hashes", "var(--s2)"], ["2", "2-byte", "var(--s1)"], ["3", "3-byte", "var(--s3)"]].filter(([k]) => hs[k]).map(([k, l, c]) => ({ label: l, value: hs[k], color: c })));
    columns($("#tr-fan"), Object.entries(t.fanout_hist).map(([k, v]) => ({ label: k, value: v })), { xName: "Transmissions per flood:", unit: "Floods" });
    $("#tr-notes").innerHTML = `Median fan-out ${fmt(t.median_fanout, 0)} observed transmissions per flood; median flood path ${fmt(t.median_hops, 0)} hops (p90 ${fmt(t.p90_hops, 0)}); ${pct(t.relayed_share)} of ${compact(t.region_floods)} regional floods were relayed at least once. Baseline: ${esc(t.baseline_kind)}.`;
  }
  // =============================================================== observers
  function observersView() {
    const loo = new Map((D.signal.loo.items || []).map((x) => [x.observer, x]));
    const rows = D.observers.map((o) => ({ ...o, pk: o.id, ld: (loo.get(o.id) || {}).liveness_delta ?? null, deg: (loo.get(o.id) || {}).repeaters_degraded ?? null }));
    table($("#obs-table"), [
      { key: "name", name: "Observer", html: (r) => `<b>${esc(r.name)}</b>${r.region ? '<span class="tag">in region</span>' : ""}<div class="mono">${esc(r.iata || "")} · ${esc((r.firmware || "").slice(0, 32))}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "observations", name: "Observations", num: true, html: (r) => compact(r.observations) },
      { key: "unique_packets", name: "Only it saw", num: true, html: (r) => compact(r.unique_packets), title: "Packets no other observer captured" },
      { key: "region_evidence", name: "Regional relay evidence", num: true, html: (r) => compact(r.region_evidence) },
      { key: "unique_region_evidence", name: "Unique evidence", num: true, html: (r) => compact(r.unique_region_evidence) },
      { key: "deg", name: "Repeaters relying on it", num: true, html: (r) => (r.deg === null ? "—" : r.deg), title: "Repeaters that would lose 'up' status without this observer" },
      { key: "median_snr", name: "Median SNR", num: true, html: (r) => (r.median_snr === null ? "—" : fmt(r.median_snr, 1) + " dB") },
      { key: "rx_index", name: "Receiver bias", num: true, html: (r) => (r.rx_index === null ? "—" : `${fmtS(r.rx_index, 1)} ±${fmt(1.96 * r.rx_se, 1)} dB`) },
      { key: "noise_floor", name: "Noise floor", num: true, html: (r) => (r.noise_floor === null || r.noise_floor === undefined ? "—" : fmt(r.noise_floor, 0) + " dBm") },
      { key: "last_seen_h", name: "Last packet", num: true, html: (r) => ago(r.last_seen_h) },
    ], rows, { sort: "region_evidence", key: "pk" });
  }
  // ================================================================= quality
  function qualityView() {
    const q = D.quality;
    const amb = q.ambiguous_share_by_hash_size || {}, cnt = q.transmissions_by_hash_size || {};
    barsH($("#q-amb"), Object.keys(cnt).filter((k) => k !== "4").map((k) => ({ label: `${k}-byte hops`, value: (amb[k] || 0) * 100, tip: row("Transmissions", compact(cnt[k])) })), { fmt: (v) => fmt(v, 1) + "%", unit: "Ambiguous (several candidates)", labelW: 100 });
    $("#q-kpis").innerHTML = [
      ["Single-candidate hops", pct(q.share_single_candidate)], ["Resolved with ≥90% posterior", pct(q.share_confident)], ["Mean posterior", fmt(q.mean_posterior, 3)],
    ].map(([a, b]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div></div>`).join("");
    table($("#q-sources"), [
      { key: "source", name: "Source" }, { key: "packets", name: "Packets", num: true, html: (r) => compact(r.packets) },
      { key: "observations", name: "Observations", num: true, html: (r) => compact(r.observations) },
      { key: "decode_errors", name: "Decode errors", num: true }, { key: "hash_mismatch", name: "Hash mismatches", num: true, title: "Packet hash recomputed locally differs from the server's" },
    ], D.meta.sources, { key: "source" });
    const C = D.collisions;
    $("#q-coll-cap").textContent = `${C.region_relays_sharing_1byte}/${C.region_relays} regional repeaters share their 1-byte hash, ${C.region_relays_sharing_2byte} share their 2-byte hash with a relay-capable node within ${D.meta.region.radius_km + 25} km.`;
    table($("#q-coll"), [
      { key: "bytes", name: "Hash", html: (r) => `${r.bytes} B` }, { key: "prefix", name: "Prefix", html: (r) => `<span class="mono">${esc(r.prefix.toUpperCase())}</span>` },
      { key: "a", name: "Node A", html: (r) => esc(nameOf(r.a)), sortv: (r) => nameOf(r.a) }, { key: "b", name: "Node B", html: (r) => esc(nameOf(r.b)), sortv: (r) => nameOf(r.b) },
      { key: "d", name: "Distance", num: true, html: (r) => (r.d === null ? "—" : fmt(r.d, 1) + " km") },
      { key: "risk", name: "Risk", html: (r) => `<span class="pill"><span class="dot" style="background:var(${r.risk === "high" ? "--serious" : r.risk === "medium" ? "--warning" : "--idle"})"></span>${esc(r.risk)}</span>` },
    ], C.pairs.map((p, i) => ({ ...p, k: i })), { sort: "bytes", key: "a", onClick: openNode });
    const CK = D.clock, cs = CK.summary || {};
    $("#q-clock-cap").textContent = `${cs.ok || 0} ok · ${cs.drift || 0} drifting · ${cs.wrong || 0} wrong · ${cs.reset || 0} reset at a reboot · ${cs.unset || 0} never set, over the regional repeaters that sent a signed advert in the last ${fmt(CK.days, 0)} days.`;
    table($("#q-clock"), [
      { key: "name", name: "Repeater", html: (r) => esc(r.name), sortv: (r) => r.name.toLowerCase() },
      { key: "category", name: "Clock", html: (r) => clockCell(r), sortv: (r) => ["ok", "drift", "reset", "wrong", "unset"].indexOf(r.category) },
      { key: "offset_s", name: "Offset now", num: true, html: (r) => esc(fmtOffset(r.offset_s)), sortv: (r) => Math.abs(r.offset_s), title: "Median of the last adverts since the clock last changed (+ = ahead)" },
      { key: "last_advert_h", name: "Last advert", num: true, html: (r) => ago(r.last_advert_h) },
      { key: "drift_s_day", name: "Drift", num: true, html: (r) => (r.drift_s_day === null ? "—" : fmtS(r.drift_s_day, 1) + " s/d"), sortv: (r) => (r.drift_s_day === null ? null : Math.abs(r.drift_s_day)) },
      { key: "reboots", name: "Reboots 7 d", num: true, html: (r) => (r.reboots ? `${r.reboots} <span class="muted">(${ago(r.last_reboot_h)} ago)</span>` : "0"), title: "Clock resets seen in its adverts: only nodes without a battery-backed RTC show them" },
      { key: "uptime_h", name: "Uptime", num: true, html: (r) => (r.uptime_h === null ? "—" : ago(r.uptime_h)), title: "Clocks that were never set count from the firmware epoch: the offset gives the uptime at the last advert" },
      { key: "adverts", name: "Adverts", num: true },
    ], CK.nodes, { sort: "category", onClick: openNode });
  }
  // ================================================================= drawer
  function openNode(pk) {
    const n = NODES.get(pk);
    const dr = $("#drawer");
    if (!n) {
      const o = OBS.get(pk);
      dr.innerHTML = `<button class="btn close" id="dclose">Close</button><h2>${esc(o ? o.name : pk.slice(0, 12))}</h2><p class="muted">Not a regional repeater in this window.</p>`;
    } else {
      const link = D.meta.node_link_template ? D.meta.node_link_template.replace("{pubkey}", encodeURIComponent(pk)) : null;
      const why = n.basis === "packets" ? `Last relay ${ago(n.gap_h)} ago; that silence spans ${fmt(n.expected_missing, 1)} of its typical gaps (measured in packets captured by the observers that usually hear it).` : n.basis === "advert-only" ? "No relay seen in the window, but a recent advert." : "No evidence in the window.";
      dr.innerHTML = `<button class="btn close" id="dclose">Close</button>
        <h2>${esc(n.name)}</h2><div class="mono">${esc(pk)}</div>
        <div style="margin-top:8px">${pill(n.status)} <span class="muted">P(alive) ${fmt(n.p_alive, 3)}</span></div>
        <p class="muted" style="font-size:0.85rem">${esc(why)}</p>
        <div class="kv">
          <div><span>Relays 1 h / 24 h</span>${fmt(n.relays_1h, 0)} / ${compact(n.relays_24h)}</div>
          <div><span>Observers capturing it</span>${n.observers}</div>
          <div><span>Debiased margin @5 km</span>${n.ref_margin === null ? "—" : fmt(n.ref_margin, 1) + " dB"}</div>
          <div><span>Transmit index</span>${n.tx_index === null ? "—" : `${fmtS(n.tx_index, 1)} ±${fmt(1.96 * n.tx_se, 1)} dB (${n.tx_links} links)`}</div>
          <div><span>Observer SNR (naive)</span>${n.naive_snr === null ? "—" : fmt(n.naive_snr, 1) + " dB"} ${n.observer_bias !== null ? `<span class="muted">(observer bias ${fmtS(n.observer_bias, 1)} dB)</span>` : ""}</div>
          <div><span>Receive index (repeater-measured)</span>${n.rx_index === null ? "—" : `${fmtS(n.rx_index, 1)} dB (${n.rx_links} links)`}</div>
          <div><span>Links / centrality / k-core</span>${n.degree} / ${fmt(n.betweenness * 100, 1)} / ${n.core}</div>
          <div><span>TX duty 1 h / 24 h</span>${pct(n.duty_1h, 2)} / ${pct(n.duty_24h, 2)}</div>
          <div><span>Last advert</span>${ago(n.last_advert_h)}</div>
          <div><span>Clock</span>${clockCell(n.clock)}${n.clock ? `<div class="muted" style="font-size:0.8rem">${esc(clockTitle(n.clock))}</div>` : ""}</div>
          <div><span>Identity</span>${esc(n.id_source || "—")}</div>
          <div><span>Type</span>${esc(n.type)}</div>
        </div>
        <h3 style="font-size:0.95rem;margin:14px 0 4px">Relays per hour (24 h)</h3><div id="d-spark"></div>
        ${n.articulation ? `<div class="note" style="margin-top:12px"><h3>Single point of failure</h3>If it fails, ${n.cuts_off.length} node(s) lose their only path: ${n.cuts_off.map((x) => esc(nameOf(x))).join(", ")}.</div>` : ""}
        <h3 style="font-size:0.95rem;margin:14px 0 4px">Neighbours (from packet paths)</h3><div id="d-neigh"></div>
        ${link ? `<p style="margin-top:14px"><a href="${esc(link)}" target="_blank" rel="noopener noreferrer">Open in the analyzer ↗</a></p>` : ""}`;
      const now = D.meta.generated;
      lineChart($("#d-spark"), { x: n.spark.map((_, i) => now - (23 - i) * 3600), series: [{ name: "Relays", values: n.spark, color: "var(--s1)", area: true }], fmtX: (t) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }), height: 140 });
      table($("#d-neigh"), [
        { key: "pk", name: "Neighbour", html: (r) => esc(nameOf(r.pk)), sortv: (r) => nameOf(r.pk) },
        { key: "w", name: "Packets", num: true, html: (r) => compact(r.w) },
        { key: "d", name: "km", num: true, html: (r) => fmt(r.d, 1) },
        { key: "snr_out", name: "SNR →", num: true, html: (r) => (r.snr_out === null ? (r.pred_out === null ? "—" : `<span class="muted">~${fmt(r.pred_out, 0)}</span>`) : fmt(r.snr_out, 1)), title: "measured median (model estimate in grey)" },
        { key: "snr_in", name: "SNR ←", num: true, html: (r) => (r.snr_in === null ? (r.pred_in === null ? "—" : `<span class="muted">~${fmt(r.pred_in, 0)}</span>`) : fmt(r.snr_in, 1)) },
      ], n.neighbors, { sort: "w", onClick: (k) => NODES.has(k) && openNode(k) });
    }
    dr.classList.add("open");
    $("#dclose").onclick = () => dr.classList.remove("open");
  }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#drawer").classList.remove("open"); });
  // ==================================================================== tabs
  const drawn = {};
  const views = { overview, repeaters, map: mapView, signal: signalView, traffic: trafficView, observers: observersView, quality: qualityView, method: () => {} };
  function show(id) {
    document.querySelectorAll("nav.tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === id));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + id));
    if (!drawn[id]) { views[id](); drawn[id] = true; }
    history.replaceState(null, "", "#" + id);
  }
  document.querySelectorAll("nav.tabs button").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));
  const themeBtn = $("#theme");
  const saved = localStorage.getItem("mi-theme");
  if (saved) document.documentElement.dataset.theme = saved;
  themeBtn.addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "light" : "dark";
    localStorage.setItem("mi-theme", document.documentElement.dataset.theme);
    if (drawn.map) { delete drawn.map; if ((location.hash || "").slice(1) === "map") show("map"); }
  });
  let rt;
  addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { const cur = (location.hash || "#overview").slice(1); Object.keys(drawn).forEach((k) => delete drawn[k]); hero(); show(views[cur] ? cur : "overview"); }, 250); });
  // ---------------------------------------------------------------- freshness
  // the page is a snapshot: say how old it is, in the reader's time zone, and warn when the
  // collector has stopped (a live analyzer will then show newer adverts and relays than this page)
  function freshness() {
    const gen = D.meta.generated, el = $("#age"), ban = $("#stale"), t = $("#gen");
    t.textContent = new Date(gen * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    t.title = new Date(gen * 1000).toISOString();
    const tick = () => {
      const h = Math.max(0, (Date.now() / 1000 - gen) / 3600);
      el.textContent = `(${ago(h)} ago)`;
      el.className = h > 2 ? "age bad" : h > 0.75 ? "age warn" : "age";
      ban.hidden = h <= 2;
      if (!ban.hidden) ban.textContent = `This snapshot is ${ago(h)} old: the collector has not run since. Repeaters, adverts and clocks may have changed; a live analyzer will show newer data.`;
    };
    tick();
    setInterval(tick, 60000);
  }
  hero();
  kpis();
  freshness();
  const start = (location.hash || "#overview").slice(1);
  show(views[start] ? start : "overview");
})();
