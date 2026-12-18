  // ---------------------------------------------------------------- data, i18n
  let D = JSON.parse(document.getElementById("report").textContent);
  const messages = JSON.parse(document.getElementById("translations").textContent);
  const french = document.documentElement.lang === "fr";
  // a place in the page language: name_fr / name_nl when the report carries it, else the English name
  const placeName = (o) => o["name_" + document.documentElement.lang] || o.name;
  const locale = { fr: "fr-BE", nl: "nl-BE" }[document.documentElement.lang] || "en-GB";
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
  let NODES = new Map(), CLOCKS = new Map(), NEIGH = new Map(), LIVE_EDGES = [], OBS = new Map();
  // index the current snapshot; re-run when the live feed swaps in a newer report
  function indexReport() {
    NODES = new Map(D.nodes.map((n) => [n.pk, n]));
    CLOCKS = new Map(((D.clock && D.clock.nodes) || []).map((c) => [c.pk, c]));
    // neighbours of every node, rebuilt from the undirected edge list (out = from that node)
    NEIGH = new Map();
  D.edges.forEach((e) => {
    const add = (pk, other, out, inn, pOut, pIn) => {
      if (!NEIGH.has(pk)) NEIGH.set(pk, []);
      NEIGH.get(pk).push({ pk: other, w: e.w, d: e.d, snr_out: out, snr_in: inn, pred_out: pOut, pred_in: pIn });
    };
    add(e.a, e.b, e.snr_ab, e.snr_ba, e.pred_ab, e.pred_ba);
    add(e.b, e.a, e.snr_ba, e.snr_ab, e.pred_ba, e.pred_ab);
  });
    LIVE_EDGES = D.edges.filter((e) => e.live).map((e) => [e.a, e.b]);
    OBS = new Map(D.observers.map((o) => [o.id, o]));
  }
  indexReport();
  const clockOf = (pk) => CLOCKS.get(pk) || null;
  const weakest = (e) => (e.pred_ab === null && e.pred_ba === null ? null : Math.min(e.pred_ab ?? Infinity, e.pred_ba ?? Infinity));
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
  const dot = (color) => `<span class="dot" style="--c:var(${color})"></span>`;
  const pill = (s) => `<span class="pill">${dot(st(s).color)}${st(s).icon} ${esc(st(s).label)}</span>`;
  // the status symbol in the theme's inks, for tables, keys and tooltips: shape and colour both
  // carry the state, so it reads without colour vision
  const GLYPH = {
    circle: '<circle cx="8" cy="8" r="4.6" style="fill:var(--c);stroke:var(--paper);stroke-width:1.6"/>',
    diamond: '<path d="M8 3 13 8 8 13 3 8Z" style="fill:var(--paper);stroke:var(--c);stroke-width:1.7"/>',
    tri: '<path d="M2.6 4h10.8L8 13.2Z" style="fill:var(--c);stroke:var(--paper);stroke-width:1.4;stroke-linejoin:round"/>',
    cross: '<path d="M4 4l8 8m0-8-8 8" style="stroke:var(--c);stroke-width:2.4;stroke-linecap:square"/>',
    ring: '<circle cx="8" cy="8" r="4" style="fill:var(--paper);stroke:var(--c);stroke-width:1.6"/>',
    small: '<circle cx="8" cy="8" r="2.2" style="fill:var(--c)"/>',
  };
  const glyph = (s, size = 12) => `<svg class="glyph" width="${size}" height="${size}" viewBox="0 0 16 16" style="--c:var(${st(s).color})" aria-hidden="true">${GLYPH[st(s).shape] || GLYPH.circle}</svg>`;
  const swatch = (color, cls = "") => `<i class="${cls}" style="--c:${color}"></i>`;
  function svg(tag, attrs = {}, parent) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  const cssv = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
  // the inline script in <head> always sets data-theme before the first paint
  const isDark = () => document.documentElement.dataset.theme === "dark";
  const kpiHtml = (arr) => arr.map(([a, b, n]) => `<div class="card kpi"><div class="k">${esc(a)}</div><div class="v">${esc(b)}</div>${n ? `<div class="n">${esc(n)}</div>` : ""}</div>`).join("");
  const searchKey = (value) => String(value ?? "").toLocaleLowerCase(locale).normalize("NFD").replace(/\p{Diacritic}/gu, "");
  const emptyNote = (text) => `<p class="muted chart-empty">${esc(text)}</p>`;
  // --------------------------------------------------------------- preferences
  const prefs = {
    get(key, fallback = null) { try { return localStorage.getItem("mi-" + key) ?? fallback; } catch { return fallback; } },
    set(key, value) { try { localStorage.setItem("mi-" + key, value); } catch { /* private mode */ } },
  };
  // ------------------------------------------------------------------- tooltip
  // Mouse: follows the pointer. Touch and pen: a tap pins it next to the tap, a tap elsewhere or
  // Escape closes it. Keyboard: elements with tabindex show it on focus.
  const tip = $("#tip");
  let pinned = null;
  function placeTip(x, y) {
    const r = tip.getBoundingClientRect();
    let left = x + 14, top = y + 14;
    if (left + r.width > innerWidth - 8) left = Math.max(8, x - r.width - 14);
    if (top + r.height > innerHeight - 8) top = Math.max(8, y - r.height - 14);
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  }
  function showTip(ev, html) {
    tip.innerHTML = html;
    tip.hidden = false;
    placeTip(ev.clientX, ev.clientY);
  }
  const hideTip = () => {
    tip.hidden = true;
    if (pinned?.matches?.(".term")) pinned.setAttribute("aria-expanded", "false");
    tip.removeAttribute("aria-live");   // only a glossary definition is announced, never a hover tip
    pinned = null;
  };
  function bindTip(el, content, onLeave) {
    el.addEventListener("pointermove", (ev) => { if (ev.pointerType === "mouse" && !pinned) showTip(ev, content(ev)); });
    el.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse" && !pinned) { hideTip(); onLeave?.(); } });
    el.addEventListener("pointerup", (ev) => {
      if (ev.pointerType === "mouse") return;
      ev.stopPropagation();
      if (pinned === el) { hideTip(); onLeave?.(); return; }
      showTip(ev, content(ev));
      pinned = el;
    });
  }
  document.addEventListener("pointerup", (ev) => { if (pinned && !tip.contains(ev.target) && !pinned.contains?.(ev.target)) hideTip(); });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !tip.hidden) hideTip(); });
  addEventListener("scroll", () => { if (pinned) hideTip(); }, { passive: true });
  const row = (k, v) => `<div class="r"><span>${esc(k)}</span><span>${v}</span></div>`;
  // --------------------------------------------------------- responsive charts
  // Every chart registers how to redraw itself; it is redrawn when its own box changes width,
  // so a resize never rebuilds tables (their sort and filters stay) or maps.
  const redraws = new Map();
  const resizer = "ResizeObserver" in window ? new ResizeObserver((entries) => {
    for (const entry of entries) {
      const item = redraws.get(entry.target), w = Math.round(entry.contentRect.width);
      if (!item || !w || Math.abs(w - item.w) < 2) continue;
      item.w = w;
      item.draw();
    }
  }) : null;
  function responsive(host, draw) {
    const known = redraws.get(host);
    redraws.set(host, { draw, w: known ? known.w : Math.round(host.clientWidth) });
    if (!known && resizer) resizer.observe(host);
  }
