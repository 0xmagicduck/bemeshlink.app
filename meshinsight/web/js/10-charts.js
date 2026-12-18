  // -------------------------------------------------------------------- scales
  const lin = (d0, d1, r0, r1) => (v) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0);
  function niceTicks(lo, hi, n = 5) {
    if (hi <= lo) hi = lo + 1;
    const span = hi - lo, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || 10 * mag;
    const t = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) t.push(+v.toFixed(10));
    return t;
  }
  // an SVG chart filling its host; `label` is the summary read by screen readers
  function frame(host, h, m = { l: 44, r: 14, t: 10, b: 26 }, label = "") {
    host.innerHTML = "";
    const W = Math.max(280, host.clientWidth || 600);
    const s = svg("svg", { viewBox: `0 0 ${W} ${h}`, width: "100%", height: h, role: "img" }, host);
    if (label) s.setAttribute("aria-label", label);
    return { s, W, H: h, m, iw: W - m.l - m.r, ih: h - m.t - m.b };
  }
  // the numbers behind a chart, folded under it (screen readers, copy and paste)
  function chartData(host, head, rows) {
    if (!rows.length) return;
    const box = document.createElement("details");
    box.className = "chart-data";
    box.innerHTML = `<summary>${esc(tr("Data table"))}</summary><div class="tscroll"><table class="data mini"><thead><tr>${head.map((h, i) => `<th${i ? ' class="num"' : ""}>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((v, i) => `<td${i ? ' class="num"' : ""}>${esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    host.appendChild(box);
  }
  const shorten = (label, n = 28) => (label.length > n ? label.slice(0, n - 1) + "…" : label);
  // ---------------------------------------------------------------- line chart
  function lineChart(host, o) {
    responsive(host, () => lineChart(host, o));
    const xs = o.x;
    const all = o.series.flatMap((se) => se.values.filter(Number.isFinite));
    if (o.band) all.push(...o.band.filter(Number.isFinite));
    if (!xs.length || !all.length) {
      host.innerHTML = emptyNote(tr("No observations for this chart."));
      return;
    }
    const fy = (v) => (v === null || v === undefined ? "—" : o.fmtY ? o.fmtY(v) : fmt(v));
    const last = (se) => [...se.values].reverse().find(Number.isFinite);
    const label = o.label || o.series.map((se) => `${se.name}: ${tr("latest")} ${fy(last(se))}, ${tr("max")} ${fy(Math.max(...se.values.filter(Number.isFinite)))}`).join(" · ");
    const F = frame(host, o.height || 220, undefined, label);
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
    svg("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, stroke: "var(--axis)" }, s);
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
    bindTip(hit, (ev) => {
      const r = s.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * F.W;
      let k = 0, best = Infinity;
      xs.forEach((x, i) => { const d = Math.abs(X(x) - px); if (d < best) { best = d; k = i; } });
      cross.setAttribute("x1", X(xs[k])); cross.setAttribute("x2", X(xs[k])); cross.setAttribute("visibility", "visible");
      let h = `<b>${esc(o.fmtX(xs[k], true))}</b>`;
      for (const se of o.series) h += row(se.name, fy(se.values[k]));
      if (o.band) h += row(o.bandName || tr("Baseline"), fy(o.band[k]));
      if (o.extra) h += o.extra(k);
      return h;
    }, () => cross.setAttribute("visibility", "hidden"));
    if (o.table !== false) {
      chartData(host, ["", ...o.series.map((se) => se.name), ...(o.band ? [o.bandName || tr("Baseline")] : [])],
        xs.map((x, i) => [o.fmtX(x, true), ...o.series.map((se) => fy(se.values[i])), ...(o.band ? [fy(o.band[i])] : [])]));
    }
  }
  // ----------------------------------------------------------- horizontal bars
  function barsH(host, items, o = {}) {
    responsive(host, () => barsH(host, items, o));
    const bh = 18, gap = 8, lw = o.labelW || 130;
    const fv = (v) => (o.fmt ? o.fmt(v) : compact(v));
    const F = frame(host, items.length * (bh + gap) + 12, { l: lw, r: 56, t: 6, b: 6 }, items.map((d) => `${d.label}: ${fv(d.value)}`).join(" · "));
    const { s, m, iw } = F;
    const max = Math.max(...items.map((d) => d.value), 1e-9);
    items.forEach((d, i) => {
      const y = m.t + i * (bh + gap), w = Math.max(1, (d.value / max) * iw);
      svg("text", { x: m.l - 8, y: y + bh / 2 + 4, "text-anchor": "end" }, s).textContent = d.label;
      const r = Math.min(4, w / 2);
      svg("path", { d: `M${m.l},${y} h${w - r} a${r},${r} 0 0 1 ${r},${r} v${bh - 2 * r} a${r},${r} 0 0 1 -${r},${r} h-${w - r} Z`, fill: d.color || "var(--s1)" }, s);
      svg("text", { x: m.l + w + 6, y: y + bh / 2 + 4 }, s).textContent = fv(d.value);
      const hit = svg("rect", { x: 0, y: y - gap / 2, width: F.W, height: bh + gap, fill: "transparent" }, s);
      bindTip(hit, () => `<b>${esc(d.label)}</b>${row(o.unit || tr("Value"), o.fmt ? o.fmt(d.value) : fmt(d.value))}${d.tip || ""}`);
    });
  }
  // ------------------------------------------------------------------- columns
  function columns(host, items, o = {}) {
    responsive(host, () => columns(host, items, o));
    const F = frame(host, o.height || 200, undefined, `${o.xName || ""} ${items.map((d) => `${d.label}: ${fmt(d.value, 0)}`).join(" · ")}`.trim());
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
      bindTip(hit, () => `<b>${esc(o.xName || "")} ${esc(d.label)}</b>${row(o.unit || tr("Count"), fmt(d.value, 0))}`);
    });
    svg("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih, stroke: "var(--axis)" }, s);
    chartData(host, [o.xName || "", o.unit || tr("Count")], items.map((d) => [d.label, fmt(d.value, 0)]));
  }
  // ------------------------------------------------------------- segmented bar
  function segBar(host, parts) {
    responsive(host, () => segBar(host, parts));
    host.innerHTML = "";
    const tot = parts.reduce((a, p) => a + p.value, 0) || 1;
    const lg = document.createElement("div");
    lg.className = "legend";
    lg.innerHTML = parts.map((p) => `<span>${swatch(p.color)}${esc(p.label)} · ${fmt(p.value, 0)} (${pct(p.value / tot)})</span>`).join("");
    host.appendChild(lg);
    const W = Math.max(280, host.clientWidth || 500);
    const s = svg("svg", { viewBox: `0 0 ${W} 26`, width: "100%", height: 26, "aria-hidden": "true" }, host);
    let x = 0;
    parts.forEach((p, i) => {
      const w = (p.value / tot) * W;
      if (w <= 0) return;
      const r = svg("rect", { x: x + (i ? 1 : 0), y: 2, width: Math.max(0, w - (i ? 2 : 1)), height: 22, rx: 4, fill: p.color }, s);
      bindTip(r, () => `<b>${esc(p.label)}</b>${row(tr("Count"), fmt(p.value, 0))}${row(tr("Share"), pct(p.value / tot, 1))}`);
      x += w;
    });
  }
  // ------------------------------------------------------------- dot plot ± CI
  function dotCI(host, items, o = {}) {
    responsive(host, () => dotCI(host, items, o));
    const rh = 22, lw = o.labelW || 190, unit = o.unit || "";
    const F = frame(host, items.length * rh + 40, { l: lw, r: 20, t: 8, b: 28 },
      `${o.name || ""}: ${items.slice(0, 12).map((d) => `${d.label} ${fmtS(d.v, 1)}${unit}`).join(", ")}${items.length > 12 ? "…" : ""}`);
    const { s, m, iw, ih } = F;
    const lo = Math.min(o.min ?? 0, ...items.map((d) => d.v - 1.96 * (d.se || 0))), hi = Math.max(o.max ?? 0, ...items.map((d) => d.v + 1.96 * (d.se || 0)));
    const X = lin(lo - 0.5, hi + 0.5, m.l, m.l + iw);
    const g = svg("g", { class: "grid" }, s);
    for (const t of niceTicks(lo - 0.5, hi + 0.5, 6)) {
      svg("line", { x1: X(t), x2: X(t), y1: m.t, y2: m.t + ih }, g);
      svg("text", { x: X(t), y: F.H - 10, "text-anchor": "middle" }, s).textContent = fmtS(t, 0) + unit;
    }
    if (o.zero !== false) svg("line", { x1: X(0), x2: X(0), y1: m.t, y2: m.t + ih, stroke: "var(--ink-2)", "stroke-width": 1 }, s);
    items.forEach((d, i) => {
      const y = m.t + i * rh + rh / 2;
      svg("text", { x: m.l - 8, y: y + 4, "text-anchor": "end" }, s).textContent = shorten(d.label);
      if (d.se) svg("line", { x1: X(d.v - 1.96 * d.se), x2: X(d.v + 1.96 * d.se), y1: y, y2: y, stroke: d.color || "var(--s1)", "stroke-width": 2, opacity: 0.45, "stroke-linecap": "round" }, s);
      svg("circle", { cx: X(d.v), cy: y, r: 4.5, fill: d.color || "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }, s);
      const hit = svg("rect", { x: 0, y: y - rh / 2, width: F.W, height: rh, fill: "transparent", class: d.pk ? "clickable" : "" }, s);
      bindTip(hit, () => `<b>${esc(d.label)}</b>${row(o.name || tr("Index"), fmtS(d.v, 1) + unit)}${d.se ? row(tr("95% interval"), `${fmtS(d.v - 1.96 * d.se, 1)} … ${fmtS(d.v + 1.96 * d.se, 1)}`) : ""}${d.tip || ""}`);
      if (d.pk) hit.addEventListener("click", () => openNode(d.pk));
    });
    chartData(host, ["", o.name || tr("Index"), tr("95% interval")],
      items.map((d) => [d.label, fmtS(d.v, 1) + unit, d.se ? `${fmtS(d.v - 1.96 * d.se, 1)} … ${fmtS(d.v + 1.96 * d.se, 1)}` : "—"]));
  }
  // ------------------------------------------------------------------ dumbbell
  function dumbbell(host, items, o) {
    responsive(host, () => dumbbell(host, items, o));
    const rh = 22, lw = 190;
    const F = frame(host, items.length * rh + 40, { l: lw, r: 20, t: 8, b: 28 }, `${o.aName} / ${o.bName}`);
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
      svg("text", { x: m.l - 8, y: y + 4, "text-anchor": "end" }, s).textContent = shorten(d.label);
      svg("line", { x1: X(d.a), x2: X(d.b), y1: y, y2: y, stroke: "var(--axis)", "stroke-width": 2 }, s);
      svg("circle", { cx: X(d.a), cy: y, r: 4.5, fill: "var(--s2)", stroke: "var(--surface)", "stroke-width": 2 }, s);
      svg("circle", { cx: X(d.b), cy: y, r: 4.5, fill: "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }, s);
      const hit = svg("rect", { x: 0, y: y - rh / 2, width: F.W, height: rh, fill: "transparent", class: "clickable" }, s);
      bindTip(hit, () => `<b>${esc(d.label)}</b>${row(o.aName, fmt(d.a, 1) + " dB")}${row(o.bName, fmt(d.b, 1) + " dB")}${d.tip || ""}`);
      hit.addEventListener("click", () => openNode(d.pk));
    });
    chartData(host, ["", o.aName, o.bName], items.map((d) => [d.label, fmt(d.a, 1) + " dB", fmt(d.b, 1) + " dB"]));
  }
  // ------------------------------------------------------------------- scatter
  function scatter(host, pts, model) {
    responsive(host, () => scatter(host, pts, model));
    const F = frame(host, 300, { l: 44, r: 30, t: 10, b: 30 }, tr`${pts.length} links: median SNR against distance`);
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
      bindTip(c, () => `${row(tr("Distance"), fmt(p[0], 1) + " km")}${row(tr("Median SNR"), fmt(p[1], 1) + " dB")}${row(tr("Samples"), p[2])}${row(tr("Kind"), p[3] ? tr("Repeater-measured") : tr("Observer-measured"))}`);
    });
    if (model && model.ok) {
      const a = Math.min(...xs, -0.5), b = Math.max(...xs, 2);
      const f = (x) => model.mu + model.beta * (x - model.xbar);
      svg("line", { x1: X(a), y1: Y(f(a)), x2: X(b), y2: Y(f(b)), stroke: "var(--ink)", "stroke-width": 2 }, s);
    }
  }
  // -------------------------------------------------------------- grouped bars
  function grouped(host, items, names) {
    responsive(host, () => grouped(host, items, names));
    const rh = 34, lw = 190;
    const F = frame(host, items.length * rh + 34, { l: lw, r: 50, t: 6, b: 26 }, names.join(" / "));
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
      svg("text", { x: m.l - 8, y: y + 15, "text-anchor": "end" }, s).textContent = shorten(d.label);
      [["a", "var(--s2)", 0], ["b", "var(--s1)", 13]].forEach(([k, c, off]) => {
        const v = Math.abs(d[k] || 0), w = Math.max(1, X(v) - m.l), r = Math.min(4, w / 2);
        svg("path", { d: `M${m.l},${y + off} h${w - r} a${r},${r} 0 0 1 ${r},${r} v${11 - 2 * r} a${r},${r} 0 0 1 -${r},${r} h-${w - r} Z`, fill: c }, s);
      });
      const hit = svg("rect", { x: 0, y: y - 2, width: F.W, height: rh, fill: "transparent" }, s);
      bindTip(hit, () => `<b>${tr`Without ${esc(d.label)}`}</b>${row(names[0], fmtS(d.a, 2) + " dB")}${row(names[1], fmtS(d.b, 2) + " dB")}${d.tip || ""}`);
    });
    chartData(host, ["", ...names], items.map((d) => [d.label, fmtS(d.a, 2) + " dB", fmtS(d.b, 2) + " dB"]));
  }
  function sparkline(vals, w = 90, h = 22) {
    if (!vals || !vals.length) return "";
    const max = Math.max(...vals, 1);
    const pts = vals.map((v, i) => `${(i / (vals.length - 1 || 1)) * (w - 4) + 2},${h - 2 - (v / max) * (h - 4)}`).join(" ");
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="var(--s1)" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
  }
  // ------------------------------------------------------------ sortable table
  // o.sort / o.dir: initial order; o.onSort(key, dir) reports a change (kept in the URL by views)
  // o.onClick(key) opens a row: the cell of the column flagged open (else the first) becomes its button
  function table(host, cols, rows, o = {}) {
    host.innerHTML = "";
    const t = document.createElement("table");
    t.className = "data";
    if (o.caption) t.createCaption().textContent = o.caption;
    const thead = t.createTHead().insertRow();
    let sortK = cols.some((c) => c.key === o.sort) ? o.sort : null, dir = o.dir || -1;
    cols.forEach((c) => {
      const th = document.createElement("th");
      th.scope = "col";
      const sort = document.createElement("button");
      sort.type = "button";
      sort.className = "table-sort";
      sort.textContent = c.name;
      th.className = [c.num ? "num" : "", c.cls || ""].join(" ").trim();
      if (c.title) th.title = c.title;
      sort.addEventListener("click", () => { dir = sortK === c.key ? -dir : -1; sortK = c.key; draw(); o.onSort?.(sortK, dir); });
      th.append(sort);
      thead.appendChild(th);
    });
    const tb = t.createTBody();
    const opener = o.onClick ? (cols.find((c) => c.open) || cols[0]) : null;
    const cell = (c, r) => {
      const h = c.html ? c.html(r) : esc(r[c.key] ?? "—");
      return c === opener && !/<(a|button)\b/.test(h) ? `<button type="button" class="row-open">${h}</button>` : h;
    };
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
      tb.innerHTML = rs.map((r) => `<tr ${o.onClick ? 'class="clickable"' : ""} data-k="${esc(r[o.key || "pk"] || "")}">${cols.map((c) => `<td class="${c.num ? "num" : ""}${c.cls ? " " + c.cls : ""}">${cell(c, r)}</td>`).join("")}</tr>`).join("");
      if (!rs.length) tb.innerHTML = tr`<tr><td class="muted" colspan="${cols.length}">No results</td></tr>`;
    }
    draw();
    if (o.onClick) {
      // the row button gives Enter and Space; its click bubbles here
      tb.onclick = (ev) => { const r = ev.target.closest("tr[data-k]"); if (r && !ev.target.closest("a,button:not(.row-open)")) o.onClick(r.dataset.k); };
    }
    const box = document.createElement("div");
    box.className = "tscroll";
    box.appendChild(t);
    host.appendChild(box);
    return { setRows: (r) => { rows = r; draw(); } };
  }
