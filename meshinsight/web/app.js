/* meshinsight dashboard — vanilla JS + SVG, no dependency. Data: <script id="report"> */
(function () {
  "use strict";
  const D = JSON.parse(document.getElementById("report").textContent);
  const messages = JSON.parse(document.getElementById("translations").textContent);
  const french = document.documentElement.lang === "fr";
  const locale = french ? "fr-BE" : "en-GB";
  const NS = "http://www.w3.org/2000/svg";
  const $ = (s, r = document) => r.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const message = (key) => Object.hasOwn(messages, key) ? messages[key] : key;
  const markup = (source) => source.replace(/>([^<>]+)<|(\b(?:title|aria-label)=")([^"]+)"/g,
    (match, content, attr, value) => {
      if (attr) return attr + esc(message(value)) + '"';
      const key = content.trim();
      return Object.hasOwn(messages, key) ? match.replace(key, () => esc(messages[key])) : match;
    });
  function tr(source, ...values) {
    if (typeof source === "string") return message(markup(source));
    const key = source.map((part, i) => part + (i < values.length ? "{" + i + "}" : "")).join("");
    if (Object.hasOwn(messages, key)) {
      return messages[key].replace(/\{(\d+)\}/g, (_, i) => String(values[i]));
    }
    return source.map((part, i) => markup(part) + (i < values.length ? String(values[i]) : "")).join("");
  }
  const NODES = new Map(D.nodes.map((n) => [n.pk, n]));
  const CLOCKS = new Map(((D.clock && D.clock.nodes) || []).map((c) => [c.pk, c]));
  const clockOf = (pk) => CLOCKS.get(pk) || null;
  // neighbours of every node, rebuilt from the undirected edge list (out = from that node)
  const NEIGH = new Map();
  D.edges.forEach((e) => {
    const add = (pk, other, out, inn, pOut, pIn) => {
      if (!NEIGH.has(pk)) NEIGH.set(pk, []);
      NEIGH.get(pk).push({ pk: other, w: e.w, d: e.d, snr_out: out, snr_in: inn, pred_out: pOut, pred_in: pIn });
    };
    add(e.a, e.b, e.snr_ab, e.snr_ba, e.pred_ab, e.pred_ba);
    add(e.b, e.a, e.snr_ba, e.snr_ab, e.pred_ba, e.pred_ab);
  });
  const LIVE_EDGES = D.edges.filter((e) => e.live).map((e) => [e.a, e.b]);
  const weakest = (e) => (e.pred_ab === null && e.pred_ba === null ? null : Math.min(e.pred_ab ?? Infinity, e.pred_ba ?? Infinity));
  const OBS = new Map(D.observers.map((o) => [o.id, o]));
  const nameOf = (pk) => (NODES.get(pk) || {}).name || (OBS.get(pk) || {}).name ||
    (pk?.startsWith("__plan") ? tr`Planned repeater ${pk.match(/\d+/)?.[0]}` : pk?.slice(0, 8) || "?");
  const fmt = (v, d = 1) => Number.isFinite(v) ? v.toLocaleString(locale, { maximumFractionDigits: d }) : "—";
  const fmtS = (v, d = 1) => (v === null || v === undefined ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d));
  const pct = (v, d = 0) => Number.isFinite(v) ? v.toLocaleString(locale, { style: "percent", maximumFractionDigits: d }) : "—";
  const compactFormatter = new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 });
  const compact = (v) => Number.isFinite(v) && v >= 1e4 ? compactFormatter.format(v) : fmt(v, 0);
  function ago(h) {
    if (h === null || h === undefined) return "—";
    if (h < 1 / 60) return "<1 min";
    if (h < 1) return fmt(h * 60, 0) + " min";
    if (h < 48) return fmt(h, 1) + " h";
    return fmt(h / 24, 1) + tr(" d");
  }
  const STATUS = {
    up: { label: tr("Up"), color: "--good", icon: "✓", shape: "circle" },
    uncertain: { label: tr("Uncertain"), color: "--warning", icon: "?", shape: "diamond" },
    "likely-down": { label: tr("Likely down"), color: "--serious", icon: "▼", shape: "tri" },
    down: { label: tr("Down"), color: "--critical", icon: "✕", shape: "cross" },
    idle: { label: tr("Advert only"), color: "--idle", icon: "○", shape: "ring" },
    retired: { label: tr("Retired (≥72 h)"), color: "--retired", icon: "–", shape: "small" },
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
    const xs = o.x;
    const all = o.series.flatMap((se) => se.values.filter(Number.isFinite));
    if (o.band) all.push(...o.band.filter(Number.isFinite));
    if (!xs.length || !all.length) {
      host.innerHTML = `<p class="muted chart-empty">${tr("No observations for this chart.")}</p>`;
      return;
    }
    const F = frame(host, o.height || 220);
    const { s, m, iw, ih } = F;
    const yMax = Math.max(o.yMin ?? 0, ...all) * 1.08 || 1;
    const yMin = o.yMin ?? 0;
    const X = lin(xs[0], xs[xs.length - 1], m.l, m.l + iw), Y = lin(yMin, o.yMaxFixed ?? yMax, m.t + ih, m.t);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(yMin, o.yMaxFixed ?? yMax, 4)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = o.fmtY ? o.fmtY(t) : compact(t);
    }
    const nx = Math.min(iw < 380 ? 3 : 6, xs.length);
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
      let segment = [];
      const segments = [segment];
      xs.forEach((x, i) => {
        if (Number.isFinite(se.values[i])) segment.push([X(x), Y(se.values[i])]);
        else if (segment.length) segments.push(segment = []);
      });
      for (const pts of segments.filter((part) => part.length)) {
        const [lastX, lastY] = pts[pts.length - 1];
        if (se.area) svg("path", { d: `M${pts[0][0]},${m.t + ih} L${pts.map((p) => p.join(",")).join(" L")} L${lastX},${m.t + ih} Z`, fill: se.color, opacity: 0.1 }, s);
        svg("polyline", { points: pts.map((p) => p.join(",")).join(" "), fill: "none", stroke: se.color, "stroke-width": 2 }, s);
        svg("circle", { cx: lastX, cy: lastY, r: 3, fill: se.color, stroke: "var(--surface)", "stroke-width": 1.5 }, s);
      }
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
      if (o.band) h += row(o.bandName || tr("Baseline"), o.band[k] === null ? "—" : (o.fmtY ? o.fmtY(o.band[k]) : fmt(o.band[k])));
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
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(d.label)}</b>${row(o.unit || tr("Value"), o.fmt ? o.fmt(d.value) : fmt(d.value))}${d.tip || ""}`));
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
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(o.xName || "")} ${esc(d.label)}</b>${row(o.unit || tr("Count"), fmt(d.value, 0))}`));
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
      r.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(p.label)}</b>${row(tr("Count"), fmt(p.value, 0))}${row(tr("Share"), pct(p.value / tot, 1))}`));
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
      hit.addEventListener("mousemove", (ev) => showTip(ev, `<b>${esc(d.label)}</b>${row(o.name || tr("Index"), fmtS(d.v, 1) + " dB")}${d.se ? row(tr("95% interval"), `${fmtS(d.v - 1.96 * d.se, 1)} … ${fmtS(d.v + 1.96 * d.se, 1)}`) : ""}${d.tip || ""}`));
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
      svg("text", { x: m.l + iw - 4, y: Y(D.meta.radio.snr_floor) - 4, "text-anchor": "end" }, s).textContent = tr`SF${D.meta.radio.sf} demod floor`;
    }
    pts.forEach((p) => {
      const c = svg("circle", { cx: X(lx(p[0])), cy: Y(p[1]), r: 4, fill: p[3] ? "var(--s2)" : "var(--s1)", opacity: 0.55, stroke: "var(--surface)", "stroke-width": 1 }, s);
      c.addEventListener("mousemove", (ev) => showTip(ev, `${row(tr("Distance"), fmt(p[0], 1) + " km")}${row(tr("Median SNR"), fmt(p[1], 1) + " dB")}${row(tr("Samples"), p[2])}${row(tr("Kind"), p[3] ? "repeater-measured" : "observer")}`));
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
      hit.addEventListener("mousemove", (ev) => showTip(ev, tr`<b>Without ${esc(d.label)}</b>${row(names[0], fmtS(d.a, 2) + " dB")}${row(names[1], fmtS(d.b, 2) + " dB")}${d.tip || ""}`));
      hit.addEventListener("mouseleave", hideTip);
    });
  }
  function sparkline(vals, w = 90, h = 22) {
    if (!vals || !vals.length) return "";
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
      th.scope = "col";
      const sort = document.createElement("button");
      sort.type = "button";
      sort.className = "table-sort";
      sort.textContent = c.name;
      if (c.num) th.className = "num";
      if (c.title) th.title = c.title;
      sort.addEventListener("click", () => { dir = sortK === c.key ? -dir : -1; sortK = c.key; draw(); });
      th.append(sort);
      thead.appendChild(th);
    });
    const tb = t.createTBody();
    function draw() {
      [...thead.children].forEach((th, i) => {
        th.setAttribute("aria-sort", cols[i].key === sortK ? (dir > 0 ? "ascending" : "descending") : "none");
      });
      const col = cols.find((c) => c.key === sortK);
      const rs = rows.slice();
      if (col) {
        const val = col.sortv || ((r) => r[col.key]);
        rs.sort((a, b) => { const x = val(a), y = val(b); if (x === y) return 0; if (x === null || x === undefined) return 1; if (y === null || y === undefined) return -1; return (x < y ? -1 : 1) * dir; });
      }
      tb.innerHTML = rs.map((r) => `<tr ${o.onClick ? 'tabindex="0"' : ""} data-k="${esc(r[o.key || "pk"] || "")}">${cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.html ? c.html(r) : esc(r[c.key] ?? "—")}</td>`).join("")}</tr>`).join("");
      if (!rs.length) tb.innerHTML = tr`<tr><td class="muted" colspan="${cols.length}">No results</td></tr>`;
    }
    draw();
    if (o.onClick) {
      tb.onclick = (ev) => { const tr = ev.target.closest("tr[data-k]"); if (tr) o.onClick(tr.dataset.k); };
      tb.onkeydown = (ev) => {
        if (ev.key === "Enter" && ev.target.matches("tr[data-k]")) {
          ev.preventDefault();
          o.onClick(ev.target.dataset.k);
        }
      };
    }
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
    const state = v == null ? [tr("No data"), "--idle"] : v >= 75 ? [tr("Healthy"), "--good"] : v >= 55 ? [tr("Degraded"), "--warning"] : v >= 35 ? [tr("Impaired"), "--serious"] : [tr("Critical"), "--critical"];
    const dlt = Number.isFinite(v) && Number.isFinite(sc.prev) ? v - sc.prev : null;
    const measured = sc.pillars.filter((p) => p.value !== null).reduce((sum, p) => sum + p.weight, 0);
    const total = sc.pillars.reduce((sum, p) => sum + p.weight, 0);
    const ci = sc.ci.every(Number.isFinite) ? tr`90% interval ${fmt(sc.ci[0], 1)}–${fmt(sc.ci[1], 1)}` : "";
    $("#score").innerHTML = tr`
      <h2>Network health</h2>
      <div class="gauge" style="--score:${v ?? 0}%;--score-color:var(${state[1]})"><div class="gauge-inner">
        <div class="value">${fmt(v, 1)}</div><div class="label">out of 100</div>
      </div></div>
      <div class="state"><span class="dot" style="background:var(${state[1]})"></span>${state[0]}</div>
      <div class="ci">${ci}${dlt === null ? "" : ` · <span class="${dlt > 0.05 ? "delta-up" : dlt < -0.05 ? "delta-down" : "delta-flat"}">${tr`${fmtS(dlt, 1)} vs previous`}</span>`}</div>
      <div class="score-coverage">${v === null ? tr("No measured score in this window.") : tr`${measured} of ${total} weight points measured`}</div>`;
    const box = $("#pillars");
    box.innerHTML = "";
    for (const p of sc.pillars) {
      const d = document.createElement("button");
      d.type = "button";
      d.className = "pillar";
      d.setAttribute("aria-expanded", "false");
      d.setAttribute("aria-controls", `pillar-${p.key}`);
      d.innerHTML = `<span class="pname">${esc(tr(p.name))}<small>${tr`${p.weight}% weight`}${p.ci ? tr` · 90% CI ${fmt(p.ci[0], 0)}–${fmt(p.ci[1], 0)}` : ""}</small></span><span class="m"></span><span class="pval">${fmt(p.value, 0)}</span>`;
      const det = document.createElement("div");
      det.className = "pillar-detail";
      det.id = `pillar-${p.key}`;
      det.textContent = p.value == null ? tr("Not available for this window.") : french ? p.detail_fr || p.detail : p.detail;
      box.appendChild(d);
      box.appendChild(det);
      d.addEventListener("click", () => d.setAttribute("aria-expanded", d.classList.toggle("open")));
      const host = d.querySelector(".m");
      const W = 300, s = svg("svg", { viewBox: `0 0 ${W} 18`, width: "100%", height: 18, preserveAspectRatio: "none" }, host);
      svg("rect", { x: 0, y: 5, width: W, height: 8, rx: 4, fill: "var(--s1-wash)" }, s);
      svg("rect", { x: 0, y: 5, width: W * (p.value || 0) / 100, height: 8, rx: 4, fill: "var(--s1)" }, s);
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
      [tr("Repeaters up"), `${up} / ${svc}`, tr`${reg.length - svc} retired · ${reg.filter((n) => n.status === "uncertain").length} uncertain`],
      [tr("Packets analysed"), compact(c.packets), tr`${compact(c.observations)} observations · ${D.meta.window_h} h`],
      [tr("Regional relays"), compact(rel), tr`${fmt(t.last3h_region_relays, 0)} relays over ${t.recent_hours ?? 3} complete h`],
      [tr("Hops resolved ≥90%"), pct(q.share_confident), tr`mean posterior ${fmt(q.mean_posterior, 2)}`],
      [tr("Observers"), `${c.observers}`, tr`${c.region_observers} inside the region`],
      [tr("Identities from own adverts"), pct((c.region_relays_identity.advert || 0) / Math.max(1, c.region_relays)), tr("Ed25519-verified locally")],
    ];
    $("#kpis").innerHTML = k.map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div><div class="n">${esc(n)}</div></div>`).join("");
  }
  // ================================================================ overview
  function overview() {
    const sev = { critical: ["--critical", "!"], warning: ["--warning", "!"], info: ["--s1", "i"], good: ["--good", "✓"] };
    const finding = (i) => `<li><span class="ic ${i.severity}" style="background:var(${sev[i.severity][0]})">${sev[i.severity][1]}</span><div><b>${esc(french ? i.title_fr || i.title : i.title)}</b><span>${esc(french ? i.detail_fr || i.detail : i.detail)}</span>${i.nodes?.length ? `<div class="finding-links">${i.nodes.slice(0, 8).map((pk) => `<button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button>`).join(" ")}</div>` : ""}</div></li>`;
    $("#insights").innerHTML = D.insights.slice(0, 4).map(finding).join("") || tr("<li>No notable event.</li>");
    $("#findings-more").hidden = D.insights.length <= 4;
    $("#other-insights").innerHTML = D.insights.slice(4).map(finding).join("");
    $("#tab-overview").onclick = (ev) => {
      const button = ev.target.closest("button[data-pk]");
      if (button) openNode(button.dataset.pk);
    };
    const reg = D.nodes.filter((n) => n.region);
    const counts = {};
    reg.forEach((n) => (counts[n.status] = (counts[n.status] || 0) + 1));
    segBar($("#status-bar"), ["up", "uncertain", "idle", "likely-down", "down", "retired"].filter((k) => counts[k]).map((k) => ({ label: st(k).label, value: counts[k], color: `var(${st(k).color})` })));
    const h = D.score.history || [];
    if (h.length >= 2) {
      const methods = [
        ["terrain-radio", "--s3", tr("Terrain-adjusted radio")],
        ["censored-radio", "--s1", tr("Censored radio")],
        ["legacy-signal", "--ink-2", tr("Legacy signal")],
      ].filter(([method]) => h.some((r) => r.score != null && (r.method || "legacy-signal") === method));
      $("#history-legend").innerHTML = methods
        .map(([, color, label]) => `<span><i style="background:var(${color})"></i>${label}</span>`).join("");
      lineChart($("#history"), {
        x: h.map((r) => r.ts),
        series: methods.map(([method, color, label]) => ({ name: label, color: `var(${color})`, area: method === D.score.method,
          values: h.map((r) => (r.method || "legacy-signal") === method ? r.score : null) })),
        fmtX: (t, long) => new Date(t * 1000).toLocaleString(locale, long ? { dateStyle: "medium", timeStyle: "short" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }),
        yMin: 0, yMaxFixed: 100, fmtY: (v) => fmt(v, 0), height: 200,
        extra: (k) => Object.entries(h[k].pillars || {}).map(([pk, pv]) => row(tr(D.score.pillars.find((p) => p.key === pk)?.name || pk), fmt(pv, 0))).join(""),
      });
    } else $("#history").innerHTML = tr`<p class="muted">History appears after the second run (${h.length} so far).</p>`;
  }
  // =============================================================== repeaters
  let repTable;
  function repeaters() {
    const cols = [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>${r.articulation ? tr('<span class="tag" title="cut vertex: its failure isolates part of the mesh">cut</span>') : ""}${r.id_source && r.id_source.startsWith("seed") ? tr('<span class="tag" title="identity from the analyzer directory, no advert decoded yet">seed</span>') : ""}<div class="mono">${esc(r.pk.slice(0, 10))}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "status", name: tr("Status"), html: (r) => pill(r.status), sortv: (r) => r.p_alive },
      { key: "p_alive", name: tr("P(alive)"), num: true, html: (r) => fmt(r.p_alive, 2), title: tr("Posterior probability the repeater is working, from its own burstiness and the activity of the observers that usually hear it") },
      { key: "gap_h", name: tr("Last evidence"), num: true, html: (r) => ago(r.gap_h) },
      { key: "relays_24h", name: tr("Relays 24 h"), html: (r) => `<div style="display:flex;gap:8px;align-items:center;justify-content:flex-end">${sparkline(r.spark)}<span style="min-width:44px;text-align:right">${compact(r.relays_24h)}</span></div>`, num: true },
      { key: "relays_1h", name: "1 h", num: true, html: (r) => fmt(r.relays_1h, 0) },
      { key: "observers", name: tr("Seen by"), num: true, title: tr("Distinct observers that captured its relays") },
      { key: "radio_margin_db", name: tr("Margin @5 km"), num: true, html: (r) => (r.radio_margin_db === null ? "—" : fmtS(r.radio_margin_db, 1) + " dB"), title: tr("Debiased expected SNR margin over the demod floor for an average receiver 5 km away") },
      { key: "range50_km", name: tr("Range 50%"), num: true, html: (r) => (r.range50_km === null || r.range50_km === undefined ? "—" : fmt(r.range50_km, 1) + " km"), title: tr("Distance at which a link to an average node works with probability 50% (censored radio model)") },
      { key: "naive_snr", name: tr("Observer SNR"), num: true, html: (r) => (r.naive_snr === null ? "—" : fmt(r.naive_snr, 1) + " dB"), title: tr("Median SNR at the observers that heard it directly — what an analyzer shows") },
      { key: "degree", name: tr("Links"), num: true },
      { key: "betweenness", name: tr("Centrality"), num: true, html: (r) => fmt(r.betweenness * 100, 1) },
      { key: "duty_1h", name: tr("TX duty 1 h"), num: true, html: (r) => pct(r.duty_1h, 2), title: tr("Observed lower bound of transmit airtime share") },
      { key: "clock", name: tr("Clock"), html: (r) => clockCell(clockOf(r.pk)), sortv: (r) => { const c = clockOf(r.pk); return c ? ["ok", "drift", "reset", "wrong", "unset"].indexOf(c.category) * 1e10 + Math.abs(c.offset_s) : -1; }, title: tr("From the time signed in its adverts over the last 7 days (observer clocks calibrated). Hover for the detail.") },
    ];
    const statuses = ["up", "uncertain", "idle", "likely-down", "down", "retired"];
    const active = new Set(statuses);
    let q = "", scope = "region";
    const chips = $("#rep-chips");
    chips.innerHTML = statuses.map((s) => `<button class="chip" aria-pressed="true" data-s="${s}"><span class="dot" style="background:var(${st(s).color})"></span>${st(s).label}</button>`).join("");
    const searchKey = (value) => value.toLocaleLowerCase(locale).normalize("NFD").replace(/\p{Diacritic}/gu, "");
    const rows = () => D.nodes.filter((n) => (scope === "all" || n.region) && active.has(n.status) &&
      (!q || searchKey(n.name).includes(q) || n.pk.startsWith(q))).sort((a, b) => b.importance - a.importance);
    repTable = table($("#rep-table"), cols, [], { onClick: openNode });
    const refresh = () => {
      const filtered = rows();
      $("#rep-count").textContent = tr`${fmt(filtered.length, 0)} results`;
      repTable.setRows(filtered);
    };
    chips.onclick = (e) => {
      const b = e.target.closest(".chip");
      if (!b) return;
      const s = b.dataset.s;
      active.has(s) ? active.delete(s) : active.add(s);
      b.setAttribute("aria-pressed", active.has(s));
      refresh();
    };
    $("#rep-q").oninput = (e) => { q = searchKey(e.target.value.trim()); refresh(); };
    $("#rep-scope").onchange = (e) => { scope = e.target.value; refresh(); };
    refresh();
  }
  // clock: category from the whole advert series (clock.py), offset = signed time − reception (+ = ahead)
  const CLOCK = {
    ok: { label: "ok", color: "--good" }, drift: { label: "drift", color: "--warning" }, wrong: { label: "wrong", color: "--serious" },
    reset: { label: tr("reset at reboot"), color: "--idle" }, unset: { label: tr("never set"), color: "--critical" },
  };
  function fmtOffset(s) {
    if (s === null || s === undefined) return "—";
    const a = Math.abs(s), side = s > 0 ? tr("ahead") : tr("behind");
    if (a >= 365 * 86400) return `${fmt(a / 86400 / 365, 1)} y ${side}`;
    if (a >= 2 * 86400) return `${fmt(a / 86400, 0)} d ${side}`;
    if (a >= 3600) return `${fmt(a / 3600, 0)} h ${side}`;
    if (a >= 60) return `${fmt(a / 60, 0)} min ${side}`;
    return `${fmt(a, 0)} s ${side}`;
  }
  function clockTitle(c) {
    if (c.category === "reset") return tr`Rebooted and the clock restarted at the firmware's default date; it was ${fmtOffset(c.good_before)} before the reboot. Usually set again soon.`;
    if (c.category === "unset") return tr`Clock never set since boot (${fmtOffset(c.offset_s)})${c.uptime_h !== null && c.uptime_h !== undefined ? `; up ${ago(c.uptime_h)} at its last advert` : ""}.`;
    return tr`Median of its last adverts: ${fmtOffset(c.offset_s)}${c.drift_s_day !== null && c.drift_s_day !== undefined ? ` · drift ${fmtS(c.drift_s_day, 1)} s/day` : ""}`;
  }
  function clockCell(c) {
    if (!c) return tr('<span class="muted" title="No signed advert in the last 7 days">—</span>');
    const k = CLOCK[c.category] || { label: c.category, color: "--idle" };
    const txt = c.category === "ok" ? "ok" : c.category === "drift" || c.category === "wrong" ? fmtOffset(c.offset_s) : k.label;
    const reb = c.reboots >= 2 ? tr` <span class="tag" title="reboots seen this week through clock resets">${c.reboots}× reboot</span>` : "";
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
    if (!window.L) { host.innerHTML = tr('<p class="cap" style="padding:16px">The map library did not load.</p>'); return; }
    const located = D.nodes.filter((n) => n.lat !== null && n.lon !== null && Math.abs(n.lat) > 0.01);
    const pos = new Map(located.map((n) => [n.pk, [n.lat, n.lon]]));
    const map = L.map(host, { zoomSnap: 1, attributionControl: true });   // integer zooms keep OSM tiles crisp
    LMAP = map;
    // tiles are muted by a CSS filter, inverted in dark mode. OpenStreetMap's tile servers require a
    // Referer: they work once the page is served over http(s) (GitHub Pages, python3 -m http.server)
    // and refuse pages opened straight from disk.
    addTiles(map, host);
    if (location.protocol === "file:") {
      const note = L.control({ position: "bottomleft" });
      note.onAdd = () => { const d = L.DomUtil.create("div", "mi-filenote"); d.textContent = tr("Background map hidden: OpenStreetMap tiles need the page served over http(s), e.g. python3 -m http.server -d site"); return d; };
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
      line.bindTooltip(`<b>${esc(nameOf(e.a))} ↔ ${esc(nameOf(e.b))}</b>${row(tr("Packets over link"), fmt(e.w, 0))}${row(tr("Distance"), fmt(e.d, 1) + " km")}${row(tr("Measured SNR →"), e.snr_ab === null ? "—" : fmt(e.snr_ab, 1) + " dB")}${row(tr("Measured SNR ←"), e.snr_ba === null ? "—" : fmt(e.snr_ba, 1) + " dB")}${row(tr("Model, weakest way"), weakest(e) === null ? "—" : fmt(weakest(e), 1) + " dB")}${e.bridge ? row(tr("Bridge"), tr("only link holding a part of the mesh")) : ""}${row(tr("Last used"), ago(e.last_h))}`, { sticky: true, className: "mi-tip" });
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
      mk.bindTooltip(`<b>${esc(n.name)}</b>${row(tr("Status"), esc(st(n.status).label))}${row(tr("P(alive)"), fmt(n.p_alive, 2))}${row(tr("Last evidence"), ago(n.gap_h))}${row(tr("Relays 24 h"), compact(n.relays_24h))}${row(tr("Links"), n.degree)}${n.articulation ? row(tr("Cut vertex"), n.cuts_off.length + tr(" node(s) depend on it")) : ""}`, { className: "mi-tip", direction: "top", offset: [0, -8] });
      mk.on("click", () => openNode(n.pk));
      if (big) fit.push(pos.get(n.pk));
    }
    for (const o of D.observers) {
      if (o.lat === null || o.lon === null || NODES.has(o.id)) continue;
      const icon = L.divIcon({ className: "mi-node", html: `<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="1.5" y="1.5" width="9" height="9" fill="${cssv("--surface")}" stroke="${cssv("--s3")}" stroke-width="2"/></svg>`, iconSize: [12, 12], iconAnchor: [6, 6] });
      L.marker([o.lat, o.lon], { icon, keyboard: false }).addTo(map)
        .bindTooltip(`<b>${esc(o.name)}</b>${row(tr("Observer"), esc(o.iata || ""))}${row(tr("Observations"), compact(o.observations))}`, { className: "mi-tip", direction: "top", offset: [0, -6] });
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
    $("#cuts").innerHTML = imp.length ? imp.map(([a, cut]) => {
      const names = cut.slice(0, 10).map(nameOf).join(", ") + (cut.length > 10 ? "…" : "");
      const detail = tr`If it fails, ${cut.length} nodes are cut off: ${names}`;
      return `<li><span class="ic warning" style="background:var(--warning)">!</span><div><b><button type="button" class="nlink tag" data-pk="${esc(a)}">${esc(nameOf(a))}</button></b><span>${esc(detail)}</span></div></li>`;
    }).join("") : tr("<li>No single point of failure among live regional repeaters.</li>");
    $("#cuts").onclick = (ev) => {
      const button = ev.target.closest("button[data-pk]");
      if (button) openNode(button.dataset.pk);
    };
  }
  // ================================================================== signal
  function signalView() {
    const m = D.signal.model;
    const sk = D.signal.samples_by_kind || {};
    $("#sig-kpis").innerHTML = [
      [tr("Links in the model"), fmt(m.n_links, 0), `${fmt(D.signal.links_by_kind.obs || 0, 0)} observer · ${fmt(D.signal.links_by_kind.discover || 0, 0)} discovery · ${fmt(D.signal.links_by_kind.trace || 0, 0)} trace`],
      [tr("Repeater-measured samples"), fmt((sk.discover || 0) + (sk.trace || 0), 0), tr("SNR written by repeaters into DISCOVER_RESP / TRACE packets")],
      [tr("Explained variance"), m.ok ? pct(m.r2) : "—", `residual σ ${fmt(m.sigma, 1)} dB`],
      [tr("Distance slope"), m.ok ? fmt(m.beta, 1) + tr(" dB/decade") : "—", tr("flattened by survivorship: links below the floor are never decoded")],
    ].map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div><div class="n">${esc(n)}</div></div>`).join("");
    const reg = D.nodes.filter((n) => n.region);
    const fl = D.meta.radio.snr_floor;
    const db = reg.filter((n) => n.naive_snr !== null && n.radio_margin_db !== null && n.naive_n >= 3)
      .map((n) => ({ pk: n.pk, label: n.name, a: n.naive_snr - fl, b: n.radio_margin_db, tip: row(tr("Observer bias"), fmtS(n.observer_bias, 1) + " dB") + row(tr("Samples"), n.naive_n) }))
      .sort((x, y) => y.b - x.b);
    if (db.length) dumbbell($("#sig-dumbbell"), db, { aName: tr("Margin at observers (naive)"), bName: tr("Debiased margin @5 km") });
    else $("#sig-dumbbell").innerHTML = tr('<p class="muted">Not enough data.</p>');
    const obs = D.observers.filter((o) => o.rx_index !== null).sort((a, b) => b.rx_index - a.rx_index).slice(0, 30)
      .map((o) => ({ label: o.name + (o.region ? " ●" : ""), v: o.rx_index, se: o.rx_se, tip: row(tr("Median SNR it reports"), fmt(o.median_snr, 1) + " dB") + row(tr("Observations"), compact(o.observations)) }));
    if (obs.length) dotCI($("#sig-obs"), obs, { name: tr("Receiver bias"), unit: " dB" });
    const tx = reg.filter((n) => n.tx_index !== null && n.tx_links >= 1).sort((a, b) => b.tx_index - a.tx_index)
      .map((n) => ({ pk: n.pk, label: n.name, v: n.tx_index, se: n.tx_se, tip: row(tr("Links"), n.tx_links) }));
    if (tx.length) dotCI($("#sig-tx"), tx, { name: tr("Transmit index"), unit: " dB" });
    else $("#sig-tx").innerHTML = tr('<p class="muted">Not enough data.</p>');
    if (D.signal.scatter.length) scatter($("#sig-scatter"), D.signal.scatter, m);
    const loo = (D.signal.loo.items || []).filter((x) => x.naive_snr_delta !== null || x.rf_delta_db !== null);
    if (loo.length) grouped($("#sig-loo"), loo.map((x) => ({ label: x.name || x.observer.slice(0, 8), a: x.naive_snr_delta, b: x.rf_delta_db, tip: row(tr("Repeaters losing 'up'"), x.repeaters_degraded) + row(tr("Liveness pillar Δ"), fmtS(x.liveness_delta, 1)) })), [tr("Naive observer-SNR median"), tr("Debiased margin (weighted median)")]);
  }
  // ================================================================= traffic
  function trafficView() {
    const t = D.traffic;
    const fx = (ts, long) => new Date(ts * 1000).toLocaleString(locale, long ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
    const base = t.baseline_region_relays && t.baseline_region_relays.some((v) => v !== null) ? t.baseline_region_relays : null;
    lineChart($("#tr-relays"), { x: t.hours, series: [{ name: tr("Regional relays"), values: t.series.region_relays, color: "var(--s1)", area: true }], band: base, bandName: tr("Same hour, previous days"), fmtX: fx });
    $("#tr-relays-legend").innerHTML = base ? tr('<span><i style="background:var(--s1)"></i>This window</span><span><i style="background:var(--ink-2)"></i>Median of the same hour on previous days (dashed)</span>') : "";
    lineChart($("#tr-air"), { x: t.hours, series: [{ name: tr("Airtime"), values: t.series.region_airtime_s, color: "var(--s1)", area: true }], fmtX: fx, fmtY: (v) => fmt(v, 0) + " s", height: 180 });
    lineChart($("#tr-net"), { x: t.hours, series: [{ name: tr("Unique packets"), values: t.series.network_packets, color: "var(--s1)", area: true }], fmtX: fx, height: 180 });
    barsH($("#tr-types"), Object.entries(t.type_mix).map(([k, v]) => ({ label: k, value: v })), { unit: tr("Packets") });
    columns($("#tr-hops"), Object.entries(t.hops_hist).map(([k, v]) => ({ label: k === "20" ? "20+" : k, value: v })), { xName: tr("Hops"), unit: tr("Floods") });
    const hs = t.hash_size_mix;
    segBar($("#tr-hash"), [["1", "1-byte path hashes", "var(--s2)"], ["2", "2-byte", "var(--s1)"], ["3", "3-byte", "var(--s3)"]].filter(([k]) => hs[k]).map(([k, l, c]) => ({ label: l, value: hs[k], color: c })));
    columns($("#tr-fan"), Object.entries(t.fanout_hist).map(([k, v]) => ({ label: k, value: v })), { xName: tr("Transmissions per flood:"), unit: tr("Floods") });
    $("#tr-notes").innerHTML = tr`Median fan-out ${fmt(t.median_fanout, 0)} observed transmissions per flood; median flood path ${fmt(t.median_hops, 0)} hops (p90 ${fmt(t.p90_hops, 0)}); ${pct(t.relayed_share)} of ${compact(t.region_floods)} regional floods were relayed at least once. Baseline: ${esc(tr(t.baseline_kind))}.`;
  }
  // =============================================================== observers
  function observersView() {
    const loo = new Map((D.signal.loo.items || []).map((x) => [x.observer, x]));
    const rows = D.observers.map((o) => ({ ...o, pk: o.id, ld: (loo.get(o.id) || {}).liveness_delta ?? null, deg: (loo.get(o.id) || {}).repeaters_degraded ?? null }));
    table($("#obs-table"), [
      { key: "name", name: tr("Observer"), html: (r) => `<b>${esc(r.name)}</b>${r.region ? tr('<span class="tag">in region</span>') : ""}<div class="mono">${esc(r.iata || "")} · ${esc((r.firmware || "").slice(0, 32))}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "observations", name: tr("Observations"), num: true, html: (r) => compact(r.observations) },
      { key: "unique_packets", name: tr("Only it saw"), num: true, html: (r) => compact(r.unique_packets), title: tr("Packets no other observer captured") },
      { key: "region_evidence", name: tr("Regional relay evidence"), num: true, html: (r) => compact(r.region_evidence) },
      { key: "unique_region_evidence", name: tr("Unique evidence"), num: true, html: (r) => compact(r.unique_region_evidence) },
      { key: "deg", name: tr("Repeaters relying on it"), num: true, html: (r) => (r.deg === null ? "—" : r.deg), title: tr("Repeaters that would lose 'up' status without this observer") },
      { key: "median_snr", name: tr("Median SNR"), num: true, html: (r) => (r.median_snr === null ? "—" : fmt(r.median_snr, 1) + " dB") },
      { key: "rx_index", name: tr("Receiver bias"), num: true, html: (r) => (r.rx_index === null ? "—" : `${fmtS(r.rx_index, 1)} ±${fmt(1.96 * r.rx_se, 1)} dB`) },
      { key: "noise_floor", name: tr("Noise floor"), num: true, html: (r) => (r.noise_floor === null || r.noise_floor === undefined ? "—" : fmt(r.noise_floor, 0) + " dBm") },
      { key: "last_seen_h", name: tr("Last packet"), num: true, html: (r) => ago(r.last_seen_h) },
    ], rows, { sort: "region_evidence", key: "pk" });
  }
  // ================================================================= quality
  function qualityView() {
    const q = D.quality;
    const amb = q.ambiguous_share_by_hash_size || {}, cnt = q.transmissions_by_hash_size || {};
    barsH($("#q-amb"), Object.keys(cnt).filter((k) => k !== "4").map((k) => ({ label: tr`${k}-byte hops`, value: (amb[k] || 0) * 100, tip: row(tr("Transmissions"), compact(cnt[k])) })), { fmt: (v) => fmt(v, 1) + "%", unit: tr("Ambiguous (several candidates)"), labelW: 100 });
    $("#q-kpis").innerHTML = [
      [tr("Single-candidate hops"), pct(q.share_single_candidate)], [tr("Resolved with ≥90% posterior"), pct(q.share_confident)], [tr("Mean posterior"), fmt(q.mean_posterior, 3)],
      [tr("Other radio settings"), compact(D.meta.receptions_excluded?.off_preset ?? 0)],
      [tr("Local transmissions excluded"), compact(D.meta.receptions_excluded?.tx ?? 0)],
    ].map(([a, b]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div></div>`).join("");
    table($("#q-sources"), [
      { key: "source", name: tr("Source") }, { key: "packets", name: tr("Packets"), num: true, html: (r) => compact(r.packets) },
      { key: "observations", name: tr("Observations"), num: true, html: (r) => compact(r.observations) },
      { key: "decode_errors", name: tr("Decode errors"), num: true }, { key: "hash_mismatch", name: tr("Hash mismatches"), num: true, title: tr("Packet hash recomputed locally differs from the server's") },
    ], D.meta.sources, { key: "source" });
    const C = D.collisions;
    $("#q-coll-cap").textContent = tr`${C.region_relays_sharing_1byte}/${C.region_relays} regional repeaters share their 1-byte hash, ${C.region_relays_sharing_2byte} share their 2-byte hash with a relay-capable node within ${D.meta.region.radius_km + 25} km.`;
    table($("#q-coll"), [
      { key: "bytes", name: tr("Hash"), html: (r) => tr`${r.bytes} B` }, { key: "prefix", name: tr("Prefix"), html: (r) => `<span class="mono">${esc(r.prefix.toUpperCase())}</span>` },
      { key: "a", name: tr("Node A"), html: (r) => esc(nameOf(r.a)), sortv: (r) => nameOf(r.a) }, { key: "b", name: tr("Node B"), html: (r) => esc(nameOf(r.b)), sortv: (r) => nameOf(r.b) },
      { key: "d", name: tr("Distance"), num: true, html: (r) => (r.d === null ? "—" : fmt(r.d, 1) + " km") },
      { key: "risk", name: tr("Risk"), html: (r) => `<span class="pill"><span class="dot" style="background:var(${r.risk === "high" ? "--serious" : r.risk === "medium" ? "--warning" : "--idle"})"></span>${esc(tr(({ high: "High", medium: "Medium", low: "Low" })[r.risk] || r.risk))}</span>` },
    ], C.pairs.map((p, i) => ({ ...p, k: i })), { sort: "bytes", key: "a", onClick: openNode });
    const CK = D.clock, cs = CK.summary || {};
    $("#q-clock-cap").textContent = tr`${cs.ok || 0} ok · ${cs.drift || 0} drifting · ${cs.wrong || 0} wrong · ${cs.reset || 0} reset at a reboot · ${cs.unset || 0} never set, over the regional repeaters that sent a signed advert in the last ${fmt(CK.days, 0)} days.`;
    table($("#q-clock"), [
      { key: "name", name: tr("Repeater"), html: (r) => esc(r.name), sortv: (r) => r.name.toLowerCase() },
      { key: "category", name: tr("Clock"), html: (r) => clockCell(r), sortv: (r) => ["ok", "drift", "reset", "wrong", "unset"].indexOf(r.category) },
      { key: "offset_s", name: tr("Offset now"), num: true, html: (r) => esc(fmtOffset(r.offset_s)), sortv: (r) => Math.abs(r.offset_s), title: tr("Median of the last adverts since the clock last changed (+ = ahead)") },
      { key: "last_advert_h", name: tr("Last advert"), num: true, html: (r) => ago(r.last_advert_h) },
      { key: "drift_s_day", name: tr("Drift"), num: true, html: (r) => (r.drift_s_day === null ? "—" : fmtS(r.drift_s_day, 1) + tr(" s/d")), sortv: (r) => (r.drift_s_day === null ? null : Math.abs(r.drift_s_day)) },
      { key: "reboots", name: tr("Reboots 7 d"), num: true, html: (r) => (r.reboots ? `${r.reboots} <span class="muted">(${tr`${ago(r.last_reboot_h)} ago`})</span>` : "0"), title: tr("Clock resets seen in its adverts: only nodes without a battery-backed RTC show them") },
      { key: "uptime_h", name: tr("Uptime"), num: true, html: (r) => (r.uptime_h === null ? "—" : ago(r.uptime_h)), title: tr("Clocks that were never set count from the firmware epoch: the offset gives the uptime at the last advert") },
      { key: "adverts", name: tr("Adverts"), num: true },
    ], CK.nodes, { sort: "category", onClick: openNode });
  }
  // ============================================================= radio model
  // same formulas as radio.py: Student-t (nu = 4) shadowing, logistic blockage
  const t4 = (t) => { const u = t / Math.sqrt(4 + t * t); return 0.5 + 0.75 * u * (1 - (u * u) / 3); };
  const logistic = (z) => (z > -40 ? 1 / (1 + Math.exp(-z)) : 0);
  const RM = {
    x: (M, d) => Math.log10(Math.max(d, 0.3)) - M.xbar,
    mean: (M, d, e = 0, b = 0) => M.mu + e + b + M.beta * RM.x(M, d),
    open: (M, d) => (M.block_a0 === null || M.block_a0 === undefined ? 1 : 1 - logistic(M.block_a0 + M.block_a1 * RM.x(M, d))),
    link: (M, d, e = 0, b = 0, loss = 0) => RM.open(M, d) * t4((RM.mean(M, d, e, b) - M.c - loss) / M.tau),
  };
  function elevation(grid, lat, lon) {
    if (!grid) return null;
    const [cols, rows] = grid.size;
    const x = (lon - grid.origin[1]) / grid.step[1], y = (lat - grid.origin[0]) / grid.step[0];
    if (x < 0 || x > cols - 1 || y < 0 || y > rows - 1) return null;
    const i = Math.min(Math.floor(x), cols - 2), j = Math.min(Math.floor(y), rows - 2);
    const a = x - i, b = y - j, k = j * cols + i, z = grid.elevation_m;
    return (1 - b) * ((1 - a) * z[k] + a * z[k + 1]) + b * ((1 - a) * z[k + cols] + a * z[k + cols + 1]);
  }
  function terrainLoss(grid, a, b, d, ha = 15, hb = 15) {
    const za = elevation(grid, ...a), zb = elevation(grid, ...b);
    if (za === null || zb === null || d < 0.1) return 0;
    const meters = d * 1000, wavelength = 299.792458 / grid.mhz;
    const n = Math.max(2, Math.min(160, Math.ceil(d / (grid.step_km * 0.5))));
    let worst = -Infinity;
    for (let i = 1; i < n; i++) {
      const t = i / n, span = meters * meters * t * (1 - t);
      const z = elevation(grid, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]));
      const above = z + span / (2 * 6371000 * 4 / 3) - ((1 - t) * (za + ha) + t * (zb + hb));
      worst = Math.max(worst, Math.SQRT2 * above / Math.sqrt(wavelength * span / meters));
    }
    const v = worst - 0.1;
    return worst <= -0.78 ? 0 : Math.min(18, Math.max(0, 6.9 + 20 * Math.log10(Math.hypot(v, 1) + v)));
  }
  function terrainLayer(grid) {
    const [cols, rows] = grid.size;
    const image = document.createElement("canvas");
    image.width = cols;
    image.height = rows;
    const ctx = image.getContext("2d");
    const z = grid.elevation_m, min = Math.min(...z), max = Math.max(...z);
    for (let j = 0; j < rows; j++) {
      for (let i = 0; i < cols; i++) {
        const value = (z[j * cols + i] - min) / (max - min || 1);
        ctx.fillStyle = `hsl(${180 - value * 139} 65% ${36 + value * 34}%)`;
        ctx.fillRect(i, rows - j - 1, 1, 1);
      }
    }
    const [lat, lon] = grid.origin, [dy, dx] = grid.step;
    return L.imageOverlay(image.toDataURL(), [[lat, lon], [lat + (rows - 1) * dy, lon + (cols - 1) * dx]],
      { opacity: 0.62, interactive: false, alt: tr("Elevation data") });
  }
  const kpiHtml = (arr) => arr.map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div>${n ? `<div class="n">${esc(n)}</div>` : ""}</div>`).join("");
  const KIND = [tr("Observer-measured"), tr("Repeater-measured"), tr("Never decoded")];
  function plScatter(host, rows, M, naive, showSilent) {
    const F = frame(host, 340, { l: 44, r: 30, t: 12, b: 30 });
    const { s, m, iw, ih } = F;
    const lx = (d) => Math.log10(Math.max(d, 0.1));
    const pts = rows.filter((r) => showSilent || r[3] !== 2).sort((a, b) => (b[3] === 2) - (a[3] === 2));
    if (!pts.length) { host.innerHTML = tr('<p class="muted">No link.</p>'); return; }
    const x0 = Math.min(-0.7, ...pts.map((r) => lx(r[0]))), x1 = Math.max(1.7, ...pts.map((r) => lx(r[0])));
    const ys = pts.map((r) => r[1]).sort((a, b) => a - b);
    const q = (p) => ys[Math.min(ys.length - 1, Math.floor(p * ys.length))];
    const y0 = Math.min(M.c - 10, q(0.01)), y1 = Math.max(20, q(0.995));
    const X = lin(x0, x1, m.l, m.l + iw), Y = lin(y0, y1, m.t + ih, m.t);
    const cy = (v) => Y(Math.max(y0, Math.min(y1, v)));
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(y0, y1, 6)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = fmt(t, 0);
    }
    for (const d of [0.2, 0.5, 1, 2, 5, 10, 20, 50, 100]) {
      if (lx(d) < x0 || lx(d) > x1) continue;
      svg("line", { x1: X(lx(d)), x2: X(lx(d)), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(lx(d)), y: F.H - 10, "text-anchor": "middle" }, s).textContent = d + " km";
    }
    svg("line", { x1: m.l, x2: m.l + iw, y1: Y(M.c), y2: Y(M.c), stroke: "var(--critical)", "stroke-width": 1 }, s);
    svg("text", { x: m.l + iw - 4, y: Y(M.c) - 4, "text-anchor": "end" }, s).textContent = tr`decode threshold ${fmt(M.c, 1)} dB`;
    const col = ["var(--s1)", "var(--s2)", "var(--ink-2)"];
    pts.forEach((p) => {
      const silent = p[3] === 2;
      const c = svg("circle", { cx: X(lx(p[0])), cy: cy(p[1]), r: silent ? 2.4 : 3.6, fill: col[p[3]], opacity: silent ? 0.28 : 0.6, stroke: silent ? "none" : "var(--surface)", "stroke-width": 1 }, s);
      c.addEventListener("mousemove", (ev) => showTip(ev, `<b>${KIND[p[3]]}</b>${row(tr("Distance"), fmt(p[0], 2) + " km")}${row(tr("Link mean (posterior)"), `${fmt(p[1], 1)} ± ${fmt(p[2], 1)} dB`)}${row(tr("Packets heard"), p[4])}${p[5] >= 0 ? row(tr("Decoded / attempts"), `${compact(p[6])} / ${compact(p[5])}`) : ""}${silent ? row(tr("P(blocked)"), pct(p[7])) : ""}${p[8] != null ? row(tr("Terrain loss"), fmt(p[8], 1) + " dB") : ""}`));
      c.addEventListener("mouseleave", hideTip);
    });
    const line = (f, attrs) => svg("polyline", { points: [0, 1, 2, 3, 4, 5, 6, 7, 8].map((k) => { const x = x0 + ((x1 - x0) * k) / 8; return `${X(x)},${cy(f(x))}`; }).join(" "), fill: "none", ...attrs }, s);
    if (naive && naive.ok) line((x) => naive.mu + naive.beta * (x - naive.xbar), { stroke: "var(--s2)", "stroke-width": 2, "stroke-dasharray": "5 4" });
    line((x) => M.mu + M.beta * (x - M.xbar), { stroke: "var(--ink)", "stroke-width": 2 });
  }
  function histo(host, bins, marks, step = 0.5) {
    const F = frame(host, 220, { l: 44, r: 14, t: 22, b: 26 });
    const { s, m, iw, ih } = F;
    const xs = bins.map((b) => b[0]);
    const x0 = Math.min(...xs, ...marks.map((k) => k.x)) - 1, x1 = Math.max(...xs, ...marks.map((k) => k.x)) + 1.5;
    const max = Math.max(...bins.map((b) => b[1]), 1);
    const X = lin(x0, x1, m.l, m.l + iw), Y = lin(0, max * 1.08, m.t + ih, m.t);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(0, max * 1.08, 4)) {
      svg("line", { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = compact(t);
    }
    for (const t of niceTicks(x0, x1, 8)) svg("text", { x: X(t), y: F.H - 8, "text-anchor": "middle" }, s).textContent = fmt(t, 0) + " dB";
    const bw = Math.max(1, X(x0 + step) - X(x0) - 1);
    bins.forEach(([x, n]) => {
      const r = svg("rect", { x: X(x), y: Y(n), width: bw, height: m.t + ih - Y(n), fill: "var(--s1)" }, s);
      r.addEventListener("mousemove", (ev) => showTip(ev, `<b>SNR ${fmt(x, 1)} … ${fmt(x + step, 1)} dB</b>${row(tr("Receptions"), compact(n))}`));
      r.addEventListener("mouseleave", hideTip);
    });
    marks.forEach((k, i) => {
      svg("line", { x1: X(k.x), x2: X(k.x), y1: m.t - 4, y2: m.t + ih, stroke: k.color, "stroke-width": 1.5, "stroke-dasharray": k.dash || "" }, s);
      svg("text", { x: X(k.x) + (k.right ? 4 : -4), y: m.t - 8 + (i % 2) * 12, "text-anchor": k.right ? "start" : "end" }, s).textContent = k.label;
    });
    svg("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, stroke: "var(--axis)" }, s);
  }
  function calibPlot(host, items) {
    const F = frame(host, 280, { l: 44, r: 16, t: 10, b: 30 });
    const { s, m, iw, ih } = F;
    const sz = Math.min(iw, ih);
    const X = lin(0, 1, m.l, m.l + sz), Y = lin(0, 1, m.t + ih, m.t + ih - sz);
    const g = svg("g", { class: "grid" }, s);
    for (const t of [0, 0.25, 0.5, 0.75, 1]) {
      svg("line", { x1: X(0), x2: X(1), y1: Y(t), y2: Y(t) }, g);
      svg("line", { x1: X(t), x2: X(t), y1: Y(0), y2: Y(1) }, g);
      svg("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }, s).textContent = pct(t);
      svg("text", { x: X(t), y: F.H - 10, "text-anchor": "middle" }, s).textContent = pct(t);
    }
    svg("line", { x1: X(0), y1: Y(0), x2: X(1), y2: Y(1), stroke: "var(--ink-2)", "stroke-dasharray": "4 3" }, s);
    svg("text", { x: X(0) + 4, y: Y(1) + 10 }, s).textContent = tr("Observed");
    svg("text", { x: X(1), y: Y(0) - 7, "text-anchor": "end" }, s).textContent = tr("Predicted");
    items.forEach((c) => {
      const tip = `<b>Fitted ${pct(c.bin[0])}–${pct(c.bin[1])}</b>${row(tr("Fitted"), pct(c.predicted, 1))}${row(tr("Calibrated"), pct(c.calibrated, 1))}${row(tr("Observed"), pct(c.observed, 1))}${row(tr("Attempts"), compact(c.attempts))}`;
      if (c.calibrated != null) svg("line", { x1: X(c.predicted), x2: X(c.calibrated), y1: Y(c.observed), y2: Y(c.observed), stroke: "var(--axis)" }, s);
      for (const [p, color] of [[c.predicted, "--s2"], [c.calibrated, "--s1"]]) {
        if (p == null) continue;
        const dot = svg("circle", { cx: X(p), cy: Y(c.observed), r: 5, fill: `var(${color})`, stroke: "var(--surface)", "stroke-width": 1.5 }, s);
        dot.addEventListener("mousemove", (ev) => showTip(ev, tip));
        dot.addEventListener("mouseleave", hideTip);
      }
    });
    host.insertAdjacentHTML("afterbegin", tr('<div class="legend"><span><i style="background:var(--s2)"></i>Fitted</span><span><i style="background:var(--s1)"></i>Calibrated</span></div>'));
  }
  function radioView() {
    const R = D.radio, M = R && R.model;
    if (!M?.ok) {
      $("#ra-body").innerHTML = `<div class="card"><p class="muted">${tr`Radio model unavailable · ${esc(tr(M?.reason || "no data"))}`}</p></div>`;
      return;
    }
    const ground = R.terrain, terrainCaption = $("#ra-terrain");
    if (ground?.status === "available") {
      terrainCaption.textContent = tr`Terrain available for ${compact(M.n_terrain_links)} fitted links (${compact(M.n_terrain_obstructed)} with estimated loss) · grid ${fmt(ground.step_km, 1)} km`;
      const source = document.createElement("a");
      source.href = ground.source;
      source.textContent = ground.dataset;
      terrainCaption.append(" · ", source);
    } else {
      terrainCaption.textContent = tr(ground?.status === "invalid-grid" ? "Elevation cache invalid for this region." :
        "No elevation grid is available. Predictions use distance and radio measurements.");
    }
    const comp = D.planner && D.planner.assumptions ? D.planner.assumptions.companion_offset_db : -10;
    const ci = M.exponent_ci || [null, null];
    $("#ra-kpis").innerHTML = kpiHtml([
      [tr("Path-loss exponent"), fmt(M.path_loss_exponent, 2), tr`90% interval ${fmt(ci[0], 2)}–${fmt(ci[1], 2)} · naive fit ${fmt(R.naive_exponent, 2)}`],
      [tr("Effective decode threshold"), fmt(R.decode_threshold, 1) + " dB", tr`datasheet ${fmt(R.datasheet_floor, 1)} dB at SF${D.meta.radio.sf}`],
      [tr("Shadowing / fading"), `${fmt(M.tau, 1)} / ${fmt(M.omega, 1)} dB`, tr("from link to link / from packet to packet")],
      [tr("Pairs never decoded"), compact(M.n_never_decoded), tr`${pct(M.blocked_expected / Math.max(1, M.n_never_decoded))} put down to blockage · ${compact(M.n_links)} links in all`],
      [tr("Counted attempts"), compact(M.attempts), tr`${R.counting_observers} observers log every copy · ${pct(1 - M.failures / Math.max(1, M.attempts), 1)} decoded, most pairs being out of reach`],
      [tr("Median receiver noise"), fmt(R.noise_median_dbm, 0) + " dBm", tr`kTB + ${fmt(R.noise_figure_db, 0)} dB noise figure = ${fmt(R.thermal_dbm, 0)} dBm`],
    ]);
    const showSilent = $("#ra-silent");
    const drawScatter = () => plScatter($("#ra-scatter"), R.scatter, M, D.signal.model, showSilent.checked);
    showSilent.onchange = drawScatter;
    drawScatter();
    const transmitters = D.nodes.filter((n) => n.region && n.tx_links > 0 && n.tx_index !== null).map((n) => ({ ...n, links: n.tx_links }));
    const best = Math.max(0, ...transmitters.map((t) => t.tx_index));
    const lds = []; for (let k = 0; k <= 60; k++) lds.push(-0.6 + (k * 2.4) / 60);
    const plSeries = [
        { name: tr("Best regional repeater ↔ average node"), values: lds.map((x) => RM.link(M, Math.pow(10, x), best, 0)), color: "var(--s3)" },
        { name: tr("Average node ↔ average node"), values: lds.map((x) => RM.link(M, Math.pow(10, x), 0, 0)), color: "var(--s1)" },
        { name: tr`Handheld (${fmtS(comp, 0)} dB) ↔ average node`, values: lds.map((x) => RM.link(M, Math.pow(10, x), comp, 0)), color: "var(--s2)" },
        { name: tr("Nothing in the way"), values: lds.map((x) => RM.open(M, Math.pow(10, x))), color: "var(--ink-2)" },
    ];
    $("#ra-plink-legend").innerHTML = plSeries.map((se) => `<span><i style="background:${se.color}"></i>${esc(se.name)}</span>`).join("");
    lineChart($("#ra-plink"), { x: lds, height: 260, yMin: 0, yMaxFixed: 1, fmtY: (v) => pct(v), fmtX: (x) => fmt(Math.pow(10, x), Math.pow(10, x) < 1 ? 1 : 0) + " km", series: plSeries });
    const hb = R.snr_hist.filter(([x]) => x >= -25 && x <= 25);
    histo($("#ra-hist"), hb, [
      { x: R.decode_threshold, label: `effective threshold ${fmt(R.decode_threshold, 1)} dB`, color: "var(--critical)", right: true },
      { x: R.datasheet_floor, label: `datasheet ${fmt(R.datasheet_floor, 0)} dB`, color: "var(--ink-2)", dash: "4 3", right: true },
      { x: R.sat_snr, label: tr`RSSI takes over above ${fmt(R.sat_snr, 0)} dB`, color: "var(--s2)", dash: "4 3" },
    ]);
    if (R.calibration.length) calibPlot($("#ra-calib"), R.calibration);
    else $("#ra-calib").innerHTML = tr('<p class="muted">No receiver logs every copy it hears: nothing to check against.</p>');
    const rv = R.receivers.filter((r) => r.noise_basis === "rssi" && r.desense_db !== null).sort((a, b) => b.desense_db - a.desense_db).slice(0, 30)
      .map((r) => ({ label: r.name + (r.region ? " ●" : ""), v: r.desense_db, tip: row(tr("Noise floor"), fmt(r.noise_dbm, 1) + " dBm") + row(tr("Daily swing"), fmt(r.noise_swing_db, 1) + " dB") + row(tr("Receptions"), compact(r.n)) }));
    if (rv.length) dotCI($("#ra-noise"), rv, { name: tr("Above thermal + NF"), unit: " dB" });
    else $("#ra-noise").innerHTML = tr('<p class="muted">No receiver reports a usable RSSI.</p>');
    const dn = R.diurnal.map((v) => (v === null ? null : v));
    const dv = dn.filter((v) => v !== null);
    if (dv.length >= 6) lineChart($("#ra-diurnal"), { x: dn.map((_, h) => h), series: [{ name: tr("Noise vs own floor"), values: dn, color: "var(--s1)" }], fmtX: (h) => String(h).padStart(2, "0") + ":00", fmtY: (v) => fmtS(v, 1) + " dB", yMin: Math.min(-1, ...dv) - 0.2, yMaxFixed: Math.max(1, ...dv) + 0.2, height: 170 });
    else $("#ra-diurnal").innerHTML = tr('<p class="muted">Not enough receivers with an hourly noise floor.</p>');
    $("#ra-offband").textContent = R.off_band.length
      ? tr`Other radio profiles are reported by ${R.off_band.map((o) => `${o.name} (${o.radio || "?"})`).join(", ")}. The analysis retains compatible receptions (SF${D.meta.radio.sf}, ${fmt(D.meta.radio.bw_khz, 1)} kHz).`
      : "";
    table($("#ra-recv"), [
      { key: "name", name: tr("Observer"), html: (r) => `<b>${esc(r.name)}</b>${r.region ? tr('<span class="tag">in region</span>') : ""}<div class="mono">${esc(r.model || "")}</div>`, sortv: (r) => r.name.toLowerCase() },
      { key: "n", name: tr("Receptions"), num: true, html: (r) => compact(r.n) },
      { key: "rssi_semantics", name: tr("RSSI reads"), html: (r) => `${esc(r.rssi_semantics)} <span class="muted">(${esc(tr(r.semantics_basis))}${r.slope !== null ? tr`, slope ${fmt(r.slope, 2)}` : ""})</span>`, title: tr("signal: power of the packet itself (rises 1 dB per dB of SNR at low SNR); total: everything in the channel") },
      { key: "noise_dbm", name: tr("Noise floor"), num: true, html: (r) => (r.noise_dbm === null ? "—" : `${fmt(r.noise_dbm, 1)} dBm${r.noise_basis !== "rssi" ? ` <span class="muted">(${esc(tr(r.noise_basis))})</span>` : ""}`) },
      { key: "desense_db", name: tr("Desense"), num: true, html: (r) => (r.desense_db === null ? "—" : fmtS(r.desense_db, 1) + " dB"), title: tr("Noise floor above kTB + noise figure: local interference, a noisy power supply, a poor filter") },
      { key: "noise_swing_db", name: tr("Daily swing"), num: true, html: (r) => (r.noise_swing_db === null ? "—" : fmt(r.noise_swing_db, 1) + " dB") },
      { key: "sat_share", name: tr("SNR pinned"), num: true, html: (r) => pct(r.sat_share), title: tr`Share of receptions above ${R.sat_snr} dB SNR, where the RSSI replaces the saturated SNR estimate` },
      { key: "rx_index", name: tr("Receive effect"), num: true, html: (r) => (r.rx_index === null ? "—" : `${fmtS(r.rx_index, 1)} ±${fmt(1.96 * r.rx_se, 1)} dB`), title: "dB of SNR it adds to every link vs an average receiver, from the censored model" },
      { key: "availability", name: tr("Availability"), num: true, html: (r) => (r.availability === null ? "—" : pct(r.availability)), title: tr("Share of copies it should decode that it logs: collisions, its own transmissions, upload gaps") },
      { key: "dup_share", name: tr("Logs every copy"), html: (r) => (r.counts_attempts ? tr`yes <span class="muted">(${pct(r.dup_share)})</span>` : tr`<span class="muted">no (${pct(r.dup_share)})</span>`), sortv: (r) => r.dup_share, title: tr("Observers that keep every copy of a flood let the model count failed attempts") },
    ], R.receivers.map((r) => ({ ...r, pk: r.id })), { sort: "n" });
    table($("#ra-tx"), [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>`, sortv: (r) => r.name.toLowerCase() },
      { key: "tx_index", name: tr("Transmit effect"), num: true, html: (r) => `${fmtS(r.tx_index, 1)} ±${fmt(1.96 * r.tx_se, 1)} dB` },
      { key: "links", name: tr("Links"), num: true },
      { key: "range50_km", name: tr("Range, 50%"), num: true, html: (r) => fmt(r.range50_km, 1) + " km", title: tr("Distance at which a link to an average node works with probability 50%") },
      { key: "range90_km", name: tr("Range, 90%"), num: true, html: (r) => fmt(r.range90_km, 1) + " km", title: tr("Short: even at 1 km a building or hill is in the way of about one path in ten") },
      { key: "handheld50_km", name: tr("Handheld, 50%"), num: true, html: (r) => fmt(r.handheld50_km, 1) + " km", title: tr`Same for a handheld at street level (${fmtS(comp, 0)} dB)` },
    ], transmitters, { sort: "range50_km", onClick: openNode });
  }
  // ================================================================= planner
  let PMAP = null;
  function addTiles(map, host) {
    host.classList.toggle("dark", isDark());
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
  }
  function components(adj, extra) {
    const nodes = new Set([...adj.keys(), ...(extra || [])]), seen = new Set(), comps = [];
    for (const s0 of nodes) {
      if (seen.has(s0)) continue;
      const comp = new Set([s0]); seen.add(s0);
      const q = [s0];
      while (q.length) { const u = q.pop(); for (const v of adj.get(u) || []) if (!seen.has(v)) { seen.add(v); comp.add(v); q.push(v); } }
      comps.push(comp);
    }
    return comps.sort((a, b) => b.size - a.size);
  }
  function cutVertices(adj) {
    const disc = new Map(), low = new Map(), aps = new Set();
    let t = 0;
    const dfs = (u, parent) => {
      disc.set(u, t); low.set(u, t); t++;
      let children = 0;
      for (const v of adj.get(u) || []) {
        if (v === parent) continue;
        if (!disc.has(v)) {
          children++;
          dfs(v, u);
          low.set(u, Math.min(low.get(u), low.get(v)));
          if (parent !== null && low.get(v) >= disc.get(u)) aps.add(u);
        } else low.set(u, Math.min(low.get(u), disc.get(v)));
      }
      if (parent === null && children > 1) aps.add(u);
    };
    for (const u of adj.keys()) if (!disc.has(u)) dfs(u, null);
    return aps;
  }
  // (exposed, main, two neighbours) among live regional repeaters, as planner.resilience
  function resilience(adj, region) {
    const main = components(adj, region)[0] || new Set();
    const exposed = new Set();
    for (const a of cutVertices(adj)) {
      const sub = new Map();
      for (const [k, vs] of adj) if (k !== a) sub.set(k, new Set([...vs].filter((v) => v !== a)));
      const comps = components(sub, [...region].filter((r) => r !== a));
      let best = null, bk = -1;
      for (const c of comps) { let k = 0; for (const v of c) if (main.has(v)) k++; if (k > bk) { bk = k; best = c; } }
      for (const c of comps) if (c !== best) for (const v of c) if (region.has(v)) exposed.add(v);
    }
    const two = new Set([...region].filter((u) => (adj.get(u) || new Set()).size >= 2));
    return { exposed, main: new Set([...main].filter((u) => region.has(u))), mainAll: main, two };
  }
  function plannerView() {
    const P = D.planner;
    if (PMAP) { PMAP.remove(); PMAP = null; }
    if (!P?.ok) {
      $("#pl-body").innerHTML = `<div class="card"><p class="muted">${tr`Planner unavailable · ${esc(tr(P?.reason || "radio model not fitted"))}`}</p></div>`;
      return;
    }
    const M = P.model, A = P.assumptions, gr = P.grid;
    const region = new Set(P.region_alive);
    const adj = new Map();
    const link = (u, v) => { if (!adj.has(u)) adj.set(u, new Set()); if (!adj.has(v)) adj.set(v, new Set()); adj.get(u).add(v); adj.get(v).add(u); };
    LIVE_EDGES.forEach(([u, v]) => link(u, v));
    region.forEach((r) => { if (!adj.has(r)) adj.set(r, new Set()); });
    const xy = (lat, lon) => [(lon - gr.lon0) * gr.kx, (lat - gr.lat0) * gr.ky];
    const nodes = Object.entries(P.nodes).map(([pk, n]) => ({ pk, lat: n[0], lon: n[1], tx: n[2], rx: n[3], region: !!n[4], xy: xy(n[0], n[1]) }));
    const base = resilience(adj, region);
    const nR = region.size;
    $("#pl-kpis").innerHTML = kpiHtml([
      [tr("Handheld coverage"), pct(P.coverage.share_50), tr`of the region with P(link) ≥ 50% · expected ${fmt(P.coverage.expected_km2, 0)} of ${fmt(P.coverage.area_km2, 0)} km²`],
      [tr("Hanging on one repeater"), `${P.base.exposed} / ${nR}`, tr("live regional repeaters cut off if a single repeater fails")],
      [tr("Outside the main mesh"), `${nR - P.base.in_main}`, tr("live regional repeaters with no path to the largest component")],
      [tr("A single neighbour"), `${nR - P.base.two_neighbours}`, tr("live regional repeaters with fewer than 2 live links")],
    ]);
    const host = $("#planmap");
    host.innerHTML = "";
    if (!window.L) { host.innerHTML = tr('<p class="cap" style="padding:16px">The map library did not load.</p>'); return; }
    const map = L.map(host, { zoomSnap: 1, preferCanvas: true });
    PMAP = map;
    const reg = D.meta.region;
    map.fitBounds(L.latLng(reg.lat, reg.lon).toBounds(reg.radius_km * 2300), { padding: [10, 10] });   // a view before any canvas layer
    addTiles(map, host);
    const dlat = gr.step_km / 2 / gr.ky, dlon = gr.step_km / 2 / gr.kx;
    const covLayer = L.layerGroup().addTo(map);
    if (P.terrain) {
      L.control.layers(null, { [tr("Coverage")]: covLayer, [tr("Elevation data")]: terrainLayer(P.terrain) },
        { position: "topright", collapsed: false }).addTo(map);
    }
    P.coverage.cells.forEach(([la, lo, p]) => {
      if (p < 0.02) return;
      L.rectangle([[la - dlat, lo - dlon], [la + dlat, lo + dlon]], { stroke: false, fillColor: cssv("--good"), fillOpacity: 0.55 * p, interactive: false }).addTo(covLayer);
    });
    L.circle([reg.lat, reg.lon], { radius: reg.radius_km * 1000, color: cssv("--s1"), weight: 1.2, dashArray: "4 4", fill: false, interactive: false }).addTo(map);
    const pos = new Map(nodes.map((n) => [n.pk, [n.lat, n.lon]]));
    LIVE_EDGES.forEach(([u, v]) => { if (pos.has(u) && pos.has(v)) L.polyline([pos.get(u), pos.get(v)], { color: cssv("--ink-2"), weight: 1, opacity: 0.35, interactive: false }).addTo(map); });
    for (const n of nodes) {
      const col = !n.region ? cssv("--ink-2") : !base.main.has(n.pk) ? cssv("--critical") : base.exposed.has(n.pk) ? cssv("--warning") : cssv("--good");
      L.circleMarker([n.lat, n.lon], { radius: n.region ? 4.5 : 3, color: cssv("--surface"), weight: 1, fillColor: col, fillOpacity: n.region ? 0.95 : 0.6 })
        .bindTooltip(`<b>${esc(nameOf(n.pk))}</b>${row(tr("Transmit effect"), fmtS(n.tx, 1) + " dB")}${row(tr("Receive effect"), fmtS(n.rx, 1) + " dB")}${n.region ? row(tr("State"), !base.main.has(n.pk) ? tr("outside the main mesh") : base.exposed.has(n.pk) ? tr("hangs on one repeater") : tr("well connected")) : ""}`, { className: "mi-tip", direction: "top" })
        .on("click", () => openNode(n.pk)).addTo(map);
    }
    const sel = L.layerGroup().addTo(map);
    const siteLayer = L.layerGroup().addTo(map);
    const side = $("#pl-side");
    const linkLines = (lat, lon, links) => links.forEach(([pk, p]) => { if (pos.has(pk)) L.polyline([[lat, lon], pos.get(pk)], { color: cssv("--s1"), weight: 1 + 2.5 * p, opacity: 0.85, dashArray: "5 4", interactive: false }).addTo(sel); });
    const linkList = (links) => links.length ? tr`<table class="data mini"><thead><tr><th>Predicted link</th><th class="num">P</th><th class="num">km</th></tr></thead><tbody>${links.slice(0, 10).map(([pk, p, d]) => `<tr><td>${esc(nameOf(pk))}</td><td class="num">${pct(p)}</td><td class="num">${fmt(d, 1)}</td></tr>`).join("")}</tbody></table>` : tr('<p class="muted">No link more likely than not: this site would hang on long shots.</p>');
    const where = (nr) => (nr ? tr`${fmt(nr.km, 1)} km ${esc(nr.dir)} of ${esc(nr.name)}` : "");
    function showSite(s, title) {
      sel.clearLayers();
      linkLines(s.lat, s.lon, s.links || []);
      L.circleMarker([s.lat, s.lon], { radius: 9, color: cssv("--s1"), weight: 2.5, fill: false, interactive: false }).addTo(sel);
      const height = elevation(P.terrain, s.lat, s.lon);
      side.innerHTML = tr`<h3>${esc(title)}</h3><p class="muted">${where(s.near)} · <span class="mono">${fmt(s.lat, 5)}, ${fmt(s.lon, 5)}</span>${height === null ? "" : ` · ${fmt(height, 0)} m`}</p>
        <div class="kv">
          <div><span>Resilience gain</span>${fmt(s.resilience, 0)}</div>
          <div><span>Handheld coverage gained</span>${fmt(s.coverage_km2, 1)} km²</div>
          <div><span>Repeaters taken off a single point of failure</span>${s.exposed_fixed}</div>
          <div><span>Repeaters joined to the main mesh</span>${s.joined_main}</div>
          <div><span>Repeaters given a second neighbour</span>${s.second_neighbour}</div>
          <div><span>P(joins the main mesh)</span>${pct(s.p_connected)}</div>
        </div>${linkList(s.links || [])}`;
    }
    function whatIf(lat, lon, off) {
      const site = [lat, lon];
      const [x, y] = xy(lat, lon);
      const links = [];
      let miss = 1;
      for (const n of nodes) {
        const d = Math.hypot(x - n.xy[0], y - n.xy[1]);
        const loss = terrainLoss(P.terrain, site, [n.lat, n.lon], d);
        const p = Math.min(RM.link(M, d, off, n.rx, loss), RM.link(M, d, n.tx, off, loss));
        if (p < 0.002) continue;
        if (base.mainAll.has(n.pk)) miss *= 1 - p;
        if (p >= A.p_link) links.push([n.pk, p, d]);
      }
      links.sort((a, b) => b[1] - a[1]);
      const g2 = new Map([...adj].map(([k, vs]) => [k, new Set(vs)]));
      g2.set("__new__", new Set());
      links.forEach(([pk]) => { g2.get("__new__").add(pk); if (!g2.has(pk)) g2.set(pk, new Set()); g2.get(pk).add("__new__"); });
      const r2 = resilience(g2, region);
      const fixed = [...base.exposed].filter((u) => !r2.exposed.has(u)).length;
      const joined = [...r2.main].filter((u) => !base.main.has(u)).length;
      const deg = [...r2.two].filter((u) => !base.two.has(u)).length;
      const comp = A.companion_offset_db, floor = gr.step_km / 3;
      let cov = 0;
      for (const [cla, clo, pb] of P.coverage.cells) {
        const [cx, cy] = xy(cla, clo);
        const d = Math.max(Math.hypot(x - cx, y - cy), floor);
        const loss = terrainLoss(P.terrain, [cla, clo], site, d, 1.5);
        const p = Math.min(RM.link(M, d, comp, off, loss), RM.link(M, d, off, comp, loss));
        if (p > pb && p >= 0.002) cov += p - pb;
      }
      const pc = 1 - miss;
      return { lat, lon, links, exposed_fixed: fixed, joined_main: joined, second_neighbour: deg, resilience: 3 * fixed + 4 * joined + deg,
               coverage_km2: cov * gr.step_km * gr.step_km * pc, p_connected: pc, near: null };
    }
    const offSel = $("#pl-off");
    const configured = String(A.new_node_offset_db);
    if (![...offSel.options].some((option) => option.value === configured)) {
      offSel.add(new Option(tr`Configured site (${fmtS(A.new_node_offset_db)} dB)`, configured));
    }
    offSel.value = configured;
    const form = $("#pl-coordinates");
    form.elements.lat.value = reg.lat;
    form.elements.lon.value = reg.lon;
    const testSite = (lat, lon) => {
      form.elements.lat.value = lat.toFixed(5);
      form.elements.lon.value = lon.toFixed(5);
      const s = whatIf(lat, lon, Number(offSel.value));
      showSite(s, tr`Site simulation · ${offSel.selectedOptions[0].text}`);
    };
    map.on("click", (ev) => {
      testSite(ev.latlng.lat, ev.latlng.lng);
    });
    form.onsubmit = (ev) => {
      ev.preventDefault();
      const lat = form.elements.lat.valueAsNumber, lon = form.elements.lon.valueAsNumber;
      testSite(lat, lon);
      map.panTo([lat, lon]);
    };
    const numIcon = (k, cls) => L.divIcon({ className: "mi-node", html: `<div class="pl-pin ${cls}">${k}</div>`, iconSize: [22, 22], iconAnchor: [11, 11] });
    const objectives = {
      greedy: { list: P.greedy, label: (s, i) => tr`Step ${i + 1} of the plan` },
      balanced: { list: P.sites.balanced, label: (s, i) => tr`Balanced site #${i + 1}` },
      resilience: { list: P.sites.resilience, label: (s, i) => tr`Resilience site #${i + 1}` },
      coverage: { list: P.sites.coverage, label: (s, i) => tr`Coverage site #${i + 1}` },
      observer: { list: P.observer_sites, label: (s, i) => tr`Observer site #${i + 1}` },
    };
    function showObserver(s, title) {
      sel.clearLayers();
      s.repeaters.forEach((pk) => { if (pos.has(pk)) L.polyline([[s.lat, s.lon], pos.get(pk)], { color: cssv("--s3"), weight: 2, dashArray: "5 4", interactive: false }).addTo(sel); });
      const detail = tr`An observer here would hear ${s.repeaters.length} repeaters currently heard by at most ${A.blind_observers} observers.`;
      side.innerHTML = `<h3>${esc(title)}</h3><p class="muted">${where(s.near)}</p><p>${esc(detail)}</p><ul>${s.repeaters.map((pk) => `<li><button type="button" class="nlink tag" data-pk="${esc(pk)}">${esc(nameOf(pk))}</button> <span class="muted">${tr`(${P.blind[pk]} observers now)`}</span></li>`).join("")}</ul>`;
    }
    side.onclick = (e) => { const a = e.target.closest("[data-pk]"); if (a) openNode(a.dataset.pk); };
    function drawObjective(key) {
      siteLayer.clearLayers();
      sel.clearLayers();
      const ob = objectives[key];
      document.querySelectorAll("#pl-obj button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.o === key));
      ob.list.forEach((s, i) => {
        L.marker([s.lat, s.lon], { icon: numIcon(i + 1, key === "observer" ? "obs" : key === "greedy" ? "plan" : ""), zIndexOffset: 2000 - i })
          .on("click", (ev) => { L.DomEvent.stopPropagation(ev); key === "observer" ? showObserver(s, ob.label(s, i)) : showSite(s, ob.label(s, i)); })
          .addTo(siteLayer);
      });
      if (ob.list.length) key === "observer" ? showObserver(ob.list[0], ob.label(ob.list[0], 0)) : showSite(ob.list[0], ob.label(ob.list[0], 0));
      else side.innerHTML = key === "observer" ? `<p class="muted">${tr`Every live regional repeater is captured by more than ${A.blind_observers} observers.`}</p>` : tr('<p class="muted">No site improves this objective.</p>');
    }
    $("#pl-obj").onclick = (e) => { const b = e.target.closest("button[data-o]"); if (b) drawObjective(b.dataset.o); };
    drawObjective("greedy");
    const nm = (pk) => esc(nameOf(pk));
    table($("#pl-greedy"), [
      { key: "k", name: tr("Step"), num: true, html: (r) => r.k + 1 },
      { key: "near", name: tr("Where"), html: (r) => `${where(r.near)}<div class="mono">${fmt(r.lat, 5)}, ${fmt(r.lon, 5)}</div>`, sortv: (r) => r.k },
      { key: "n_links", name: tr("Links"), num: true },
      { key: "resilience", name: tr("Resilience"), num: true, html: (r) => `${fmt(r.resilience, 0)} <span class="muted">(${r.exposed_fixed} / ${r.joined_main} / ${r.second_neighbour})</span>`, title: tr("3 × repeaters off a single point of failure + 4 × joined to the main mesh + 1 × given a second neighbour") },
      { key: "coverage_km2", name: tr("Coverage"), num: true, html: (r) => fmt(r.coverage_km2, 1) + " km²" },
      { key: "after", name: tr("Afterwards"), html: (r) => tr`${r.after.exposed} hanging on one repeater · ${r.after.in_main} in the main mesh · ${fmt(r.after.expected_coverage_km2, 0)} km² covered`, sortv: (r) => r.k },
    ], P.greedy.map((g, k) => ({ ...g, k, kk: String(k) })), { sort: "k", dir: 1, key: "kk", onClick: (k) => { drawObjective("greedy"); const s = P.greedy[+k]; showSite(s, tr`Step ${+k + 1} of the plan`); map.panTo([s.lat, s.lon]); } });
    table($("#pl-upg"), [
      { key: "name", name: tr("Repeater"), html: (r) => `<b>${esc(r.name)}</b>`, sortv: (r) => (r.name || "").toLowerCase() },
      { key: "tx", name: tr("Transmit effect now"), num: true, html: (r) => fmtS(r.tx, 1) + " dB" },
      { key: "score", name: tr("Score"), num: true, html: (r) => fmt(r.score, 2) },
      { key: "resilience", name: tr("Resilience"), num: true, html: (r) => `${fmt(r.resilience, 0)} <span class="muted">(${r.exposed_fixed} / ${r.joined_main} / ${r.second_neighbour})</span>` },
      { key: "coverage_km2", name: tr("Coverage"), num: true, html: (r) => fmt(r.coverage_km2, 1) + " km²" },
      { key: "new_links", name: tr("New links"), html: (r) => (r.new_links.length ? r.new_links.slice(0, 4).map(([pk, p]) => `${nm(pk)} <span class="muted">${pct(p)}</span>`).join(", ") + (r.new_links.length > 4 ? ` +${r.new_links.length - 4}` : "") : tr('<span class="muted">none</span>')), sortv: (r) => r.new_links.length },
    ], P.upgrades, { sort: "score", onClick: openNode });
    $("#pl-terrain").textContent = P.terrain ? tr("Terrain-adjusted predictions within the elevation grid.") : "";
    $("#pl-assume").textContent = tr`Assumptions: a link counts when it works both ways with P ≥ ${pct(A.p_link)}; a new repeater is ${fmtS(A.new_node_offset_db, 0)} dB vs an average node, a handheld ${fmtS(A.companion_offset_db, 0)} dB, an upgrade +${fmt(A.upgrade_db, 0)} dB; ${fmt(A.grid_km, 1)} km grid. Local obstructions and exact antenna heights still need a site visit.`;
  }
  // ================================================================= drawer
  function openNode(pk) {
    if (!pk) return;
    const n = NODES.get(pk);
    const dr = $("#drawer");
    if (!dr.open) dr.showModal();
    if (!n) {
      const o = OBS.get(pk);
      dr.innerHTML = tr`<button class="btn close" id="dclose">Close</button><h2>${esc(o ? o.name : pk.slice(0, 12))}</h2><p class="muted">Not a regional repeater in this window.</p>`;
    } else {
      const link = D.meta.node_link_template ? D.meta.node_link_template.replace("{pubkey}", encodeURIComponent(pk)) : null;
      const why = n.basis === "packets" ? tr`Last relay ${ago(n.gap_h)} ago; that silence spans ${fmt(n.expected_missing, 1)} of its typical gaps (measured in packets captured by the observers that usually hear it).` : n.basis === "advert-only" ? tr("No relay seen in the window, but a recent advert.") : tr("No evidence in the window.");
      dr.innerHTML = tr`<button class="btn close" id="dclose">Close</button>
        <h2>${esc(n.name)}</h2><div class="mono">${esc(pk)}</div>
        <div style="margin-top:8px">${pill(n.status)} <span class="muted">P(alive) ${fmt(n.p_alive, 3)}</span></div>
        <p class="muted" style="font-size:0.85rem">${esc(why)}</p>
        <div class="kv">
          <div><span>Relays 1 h / 24 h</span>${fmt(n.relays_1h, 0)} / ${compact(n.relays_24h)}</div>
          <div><span>Observers capturing it</span>${n.observers}</div>
          <div><span>Transmit index</span>${n.tx_index === null ? "—" : `${fmtS(n.tx_index, 1)} ±${fmt(1.96 * n.tx_se, 1)} dB (${tr`${n.tx_links} links`})`}</div>
          <div><span>Observer SNR (naive)</span>${n.naive_snr === null ? "—" : fmt(n.naive_snr, 1) + " dB"} ${n.observer_bias !== null ? `<span class="muted">(${tr("Observer bias")} ${fmtS(n.observer_bias, 1)} dB)</span>` : ""}</div>
          <div><span>Receive index (repeater-measured)</span>${n.rx_index === null ? "—" : `${fmtS(n.rx_index, 1)} dB (${tr`${n.rx_links} links`})`}</div>
          <div><span>Open-path RF margin at 5 km</span>${n.radio_margin_db == null ? "—" : fmtS(n.radio_margin_db, 1) + " dB"}</div>
          <div><span>Range 50% / 90% · handheld 50%</span>${n.range50_km === null || n.range50_km === undefined ? "—" : `${fmt(n.range50_km, 1)} / ${fmt(n.range90_km, 1)} · ${fmt(n.handheld50_km, 1)} km`}</div>
          <div><span>Links / centrality / k-core</span>${n.degree} / ${fmt(n.betweenness * 100, 1)} / ${n.core}</div>
          <div><span>TX duty 1 h / 24 h</span>${pct(n.duty_1h, 2)} / ${pct(n.duty_24h, 2)}</div>
          <div><span>Last advert</span>${ago(n.last_advert_h)}</div>
          <div><span>Clock</span>${clockCell(clockOf(pk))}${clockOf(pk) ? `<div class="muted" style="font-size:0.8rem">${esc(clockTitle(clockOf(pk)))}</div>` : ""}</div>
          <div><span>Identity</span>${esc(n.id_source || "—")}</div>
          <div><span>Type</span>${esc(n.type)}</div>
        </div>
        ${n.spark ? tr`<h3 style="font-size:0.95rem;margin:14px 0 4px">Relays per hour (24 h)</h3><div id="d-spark"></div>` : ""}
        ${n.articulation ? tr`<div class="note" style="margin-top:12px"><h3>Single point of failure</h3>${esc(tr`If it fails, ${n.cuts_off.length} nodes are cut off: ${n.cuts_off.map(nameOf).join(", ")}`)}</div>` : ""}
        <h3 style="font-size:0.95rem;margin:14px 0 4px">Neighbours (from packet paths)</h3><div id="d-neigh"></div>
        ${link ? tr`<p style="margin-top:14px"><a href="${esc(link)}" target="_blank" rel="noopener noreferrer">Open in the analyzer ↗</a></p>` : ""}`;
      const now = D.meta.generated;
      if (n.spark) lineChart($("#d-spark"), { x: n.spark.map((_, i) => now - (23 - i) * 3600), series: [{ name: tr("Relays"), values: n.spark, color: "var(--s1)", area: true }], fmtX: (t) => new Date(t * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }), height: 140 });
      table($("#d-neigh"), [
        { key: "pk", name: tr("Neighbour"), html: (r) => esc(nameOf(r.pk)), sortv: (r) => nameOf(r.pk) },
        { key: "w", name: tr("Packets"), num: true, html: (r) => compact(r.w) },
        { key: "d", name: "km", num: true, html: (r) => fmt(r.d, 1) },
        { key: "snr_out", name: "SNR →", num: true, html: (r) => (r.snr_out === null ? (r.pred_out === null ? "—" : `<span class="muted">~${fmt(r.pred_out, 0)}</span>`) : fmt(r.snr_out, 1)), title: tr("measured median (model estimate in grey)") },
        { key: "snr_in", name: "SNR ←", num: true, html: (r) => (r.snr_in === null ? (r.pred_in === null ? "—" : `<span class="muted">~${fmt(r.pred_in, 0)}</span>`) : fmt(r.snr_in, 1)) },
      ], (NEIGH.get(pk) || []).slice().sort((x, y) => y.w - x.w).slice(0, 25), { sort: "w", onClick: (k) => NODES.has(k) && openNode(k) });
    }
    $("#dclose").onclick = () => dr.close();
    $("#dclose").focus();
  }
  // ==================================================================== tabs
  const drawn = {};
  const views = { overview, repeaters, map: mapView, signal: signalView, radio: radioView, planner: plannerView, traffic: trafficView, observers: observersView, quality: qualityView, method: () => {} };
  const tabs = [...document.querySelectorAll("nav.tabs button")];
  for (const b of tabs) {
    b.id = `nav-${b.dataset.tab}`;
    b.setAttribute("aria-controls", `tab-${b.dataset.tab}`);
    const panel = $(`#tab-${b.dataset.tab}`);
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", b.id);
  }
  function show(id) {
    for (const b of tabs) {
      const selected = b.dataset.tab === id;
      b.setAttribute("aria-selected", selected);
      b.tabIndex = selected ? 0 : -1;
      $(`#tab-${b.dataset.tab}`).classList.toggle("active", selected);
    }
    if (!drawn[id]) { views[id](); drawn[id] = true; }
    if (id === "map" && LMAP) LMAP.invalidateSize();
    if (id === "planner" && PMAP) PMAP.invalidateSize();
    const language = $("#language");
    language.hash = id;
    if (location.hash !== "#content") history.replaceState(null, "", "#" + id);
    tabs.find((b) => b.dataset.tab === id)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  tabs.forEach((b, i) => {
    b.addEventListener("click", () => show(b.dataset.tab));
    b.addEventListener("keydown", (e) => {
      const next = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i + tabs.length - 1) % tabs.length,
        Home: 0, End: tabs.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      tabs[next].focus();
      show(tabs[next].dataset.tab);
    });
  });
  document.querySelectorAll("[data-view]").forEach((b) => b.onclick = () => {
    show(b.dataset.view);
    $(`#nav-${b.dataset.view}`).focus();
  });
  const themeBtn = $("#theme");
  const saved = localStorage.getItem("mi-theme");
  if (saved === "dark" || saved === "light") document.documentElement.dataset.theme = saved;
  themeBtn.setAttribute("aria-pressed", isDark());
  themeBtn.addEventListener("click", () => {
    const dark = isDark();
    document.documentElement.dataset.theme = dark ? "light" : "dark";
    themeBtn.setAttribute("aria-pressed", !dark);
    localStorage.setItem("mi-theme", document.documentElement.dataset.theme);
    for (const k of ["map", "planner"]) if (drawn[k]) { delete drawn[k]; if ((location.hash || "").slice(1) === k) show(k); }
  });
  let rt;
  const currentView = () => {
    const id = location.hash.slice(1);
    return Object.hasOwn(views, id) ? id : "overview";
  };
  addEventListener("resize", () => {
    clearTimeout(rt);
    rt = setTimeout(() => {
      const cur = currentView();
      for (const id of Object.keys(drawn)) {
        if (id !== "map" && id !== "planner" && id !== "repeaters") delete drawn[id];
      }
      show(cur);
      if (cur === "map" && LMAP) LMAP.invalidateSize();
      if (cur === "planner" && PMAP) PMAP.invalidateSize();
    }, 250);
  });
  // ---------------------------------------------------------------- freshness
  // the page is a snapshot: say how old it is, in the reader's time zone, and warn when the
  // collector has stopped (a live analyzer will then show newer adverts and relays than this page)
  function freshness() {
    const gen = D.meta.last_reception ?? (D.meta.counts.observations ? D.meta.generated : null);
    const el = $("#age"), ban = $("#stale"), t = $("#gen");
    if (gen !== null) {
      const date = new Date(gen * 1000);
      t.textContent = date.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
      t.dateTime = t.title = date.toISOString();
    } else {
      t.removeAttribute("datetime");
    }
    const tick = () => {
      const h = Math.max(0, (Date.now() / 1000 - gen) / 3600);
      const noData = !D.meta.counts.observations;
      el.textContent = noData ? tr("No receptions") : h > 2 ? tr("Data delayed") : h > 0.75 ? tr("Awaiting new data") : tr("Data current");
      el.className = noData || h > 2 ? "age bad" : h > 0.75 ? "age warn" : "age";
      ban.hidden = !noData && h <= 2;
      if (!ban.hidden) ban.textContent = noData ? tr("The analysis window contains no receptions.") :
        tr`The latest reception is ${ago(h)} old. This dashboard reflects the mesh as it was then.`;
    };
    tick();
    setInterval(tick, 60000);
  }
  function pwa() {
    if (!isSecureContext || !("serviceWorker" in navigator)) return;
    const alertButton = $("#alerts"), installButton = $("#install"), status = $("#alert-status");
    const lang = french ? "fr" : "en", settingsKey = "mi-alerts:" + new URL(".", location.href).pathname;
    const registration = navigator.serviceWorker.register("sw.js");
    const feedback = (text) => { status.textContent = text; status.hidden = !text; };
    let installPrompt, enabled = false, remote = false, polling = false;
    const getSettings = () => {
      try { return JSON.parse(localStorage.getItem(settingsKey)) || {}; }
      catch { return {}; }
    };
    const saveSettings = (value) => localStorage.setItem(settingsKey, JSON.stringify(value));
    addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      installPrompt = event;
      installButton.hidden = false;
    });
    installButton.onclick = async () => {
      if (!installPrompt) return;
      await installPrompt.prompt();
      installPrompt = null;
      installButton.hidden = true;
    };
    addEventListener("appinstalled", () => { installButton.hidden = true; });

    async function checkAlerts(initial = false) {
      if (polling || remote || !enabled || !navigator.onLine || Notification.permission !== "granted") return;
      polling = true;
      try {
        const response = await fetch("alerts.json", { cache: "no-store" });
        if (!response.ok) return;
        const data = await response.json();
        const active = !data.last_reception || Date.now() / 1000 - data.last_reception > data.stale_after
          ? [data.stale] : data.alerts;
        const seen = new Set(getSettings().seen || []);
        const fresh = active.filter((alert) => !seen.has(alert.id));
        if (fresh.length && !initial && enabled) {
          const reg = await registration;
          await reg.showNotification("BruMesh Insight", { body: fresh.map((a) => a[lang]).join("\n"),
            tag: "mesh", icon: "app-192.png", data: { lang, view: fresh[0].view } });
        }
        if (enabled) saveSettings({ enabled: true, seen: active.map((a) => a.id) });
      } catch {
        // A temporary disconnect is retried at the next poll.
      } finally {
        polling = false;
      }
    }

    async function changeSubscription(reg, subscription, remove) {
      const response = await fetch("api/v1/push/subscriptions", { method: remove ? "DELETE" : "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...subscription.toJSON(), lang }) });
      if (!response.ok) throw new Error("push-registration-failed");
      if (remove) await subscription.unsubscribe();
    }

    registration.then(async (reg) => {
      if (!("Notification" in window)) return;
      const sub = await reg.pushManager?.getSubscription();
      remote = Boolean(sub);
      enabled = Notification.permission === "granted" && (remote || Boolean(getSettings().enabled));
      alertButton.hidden = false;
      alertButton.setAttribute("aria-pressed", enabled);
      if (remote) changeSubscription(reg, sub, false).catch(() => {});
      else if (enabled) checkAlerts();
      setInterval(checkAlerts, 60_000);
    }).catch(() => {});

    alertButton.onclick = async () => {
      alertButton.disabled = true;
      try {
        const reg = await registration;
        const existing = await reg.pushManager?.getSubscription();
        if (enabled) {
          if (existing) {
            try { await changeSubscription(reg, existing, true); }
            catch { await existing.unsubscribe(); }
          }
          enabled = remote = false;
          saveSettings({ enabled: false });
          feedback(tr("Mesh alerts disabled."));
        } else {
          const permission = await Notification.requestPermission();
          if (permission !== "granted") {
            feedback(tr("Allow notifications in your browser to enable mesh alerts."));
            return;
          }
          if (reg.pushManager) {
            let subscription = existing;
            try {
              const reply = await fetch("api/v1/push", { cache: "no-store" });
              const config = reply.ok ? await reply.json() : {};
              if (config.public_key) {
                subscription ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: config.public_key });
                await changeSubscription(reg, subscription, false);
                remote = true;
              }
            } catch {
              if (subscription && !existing) await subscription.unsubscribe();
            }
          }
          enabled = true;
          saveSettings({ enabled: true });
          if (!remote) await checkAlerts(true);
          feedback(remote ? tr("Mesh alerts enabled, even when the app is closed.") :
            tr("Mesh alerts enabled while the dashboard is open."));
        }
        alertButton.setAttribute("aria-pressed", enabled);
      } catch {
        feedback(tr("Alerts are unavailable in this browser."));
      } finally {
        alertButton.disabled = false;
      }
    };
  }
  hero();
  kpis();
  freshness();
  pwa();
  show(currentView());
  addEventListener("hashchange", () => show(currentView()));
})();
