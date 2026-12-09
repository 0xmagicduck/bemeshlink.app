  // --------------------------------------------------------------- map helpers
  // Repeaters are drawn on the map's canvas, not as one DOM element each: a national map holds
  // over a thousand of them and DOM markers made panning and zooming stutter. Status is carried
  // by shape as well as colour (colour-blind safe), drawn in a 16 px box scaled to `size`.
  // Keyboard users reach every repeater through the search (Ctrl+K), not 600 tab stops.
  let NodeDot = null;
  function nodeDotClass() {
    if (NodeDot) return NodeDot;
    const TAU = 2 * Math.PI;
    NodeDot = L.CircleMarker.extend({
      options: { shape: "dot", fillColor: "#888", ring: false, size: 16, halo: null, surface: "#fff", ink: "#000" },
      initialize(latlng, options) {
        L.CircleMarker.prototype.initialize.call(this, latlng, { ...options, radius: (options.size || 16) / 2 });
      },
      _updatePath() {
        const renderer = this._renderer, ctx = renderer._ctx;
        if (!ctx) { renderer._updateCircle(this); return; }        // SVG renderer: a plain circle
        if (!renderer._drawing || this._empty()) return;
        const o = this.options, p = this._point, k = o.size / 16, col = o.fillColor;
        ctx.save();
        ctx.translate(Math.round(p.x), Math.round(p.y));
        ctx.scale(k, k);
        ctx.globalAlpha = 1;
        ctx.setLineDash([]);
        ctx.lineJoin = "miter";
        if (o.halo) { ctx.shadowColor = o.halo; ctx.shadowBlur = 4 * k; }
        const paint = (fill, stroke, width) => {
          if (fill) { ctx.fillStyle = fill; ctx.fill(); }
          ctx.shadowBlur = 0;
          if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = width; ctx.stroke(); }
        };
        if (o.ring) { ctx.beginPath(); ctx.arc(0, 0, 7.2, 0, TAU); ctx.strokeStyle = o.ink; ctx.lineWidth = 1.2; ctx.stroke(); }
        ctx.beginPath();
        if (o.shape === "diamond") {
          const d = 4.5 * Math.SQRT2;
          ctx.moveTo(0, -d); ctx.lineTo(d, 0); ctx.lineTo(0, d); ctx.lineTo(-d, 0); ctx.closePath();
          paint(col, o.surface, 1.5);
        } else if (o.shape === "tri") {
          ctx.moveTo(-5.5, -4); ctx.lineTo(5.5, -4); ctx.lineTo(0, 5.5); ctx.closePath();
          paint(col, o.surface, 1.5);
        } else if (o.shape === "cross") {
          ctx.moveTo(-4.5, -4.5); ctx.lineTo(4.5, 4.5); ctx.moveTo(4.5, -4.5); ctx.lineTo(-4.5, 4.5);
          ctx.lineCap = "round";
          paint(null, col, 3);
        } else if (o.shape === "ring") { ctx.arc(0, 0, 4.5, 0, TAU); paint(o.surface, col, 2.2); }
        else if (o.shape === "small") { ctx.arc(0, 0, 3, 0, TAU); paint(o.surface, col, 1.4); }
        else { ctx.arc(0, 0, 5, 0, TAU); paint(col, o.surface, 1.5); }
        ctx.restore();
      },
    });
    return NodeDot;
  }
  // one repeater on a canvas renderer; a click opens its detail and does not reach the map.
  // `palette` holds the theme colours, read once per map rather than once per repeater.
  const mapPalette = () => ({ surface: cssv("--surface"), ink: cssv("--ink") });
  function nodeDot(latlng, node, { shape, color, ring = false, size = 16, halo = null, renderer, palette }) {
    const Dot = nodeDotClass();
    return new Dot(latlng, { renderer, shape, fillColor: color, ring, size, halo, ...palette, bubblingMouseEvents: false })
      .on("click", () => openNode(node.pk));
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
  // P(reach the main mesh) for a handheld in the street (report.coverage.grid, one byte per cell,
  // north row first, 255 outside the region) as an image with three coverage classes.
  // A fine map comes zlib-compressed, each row stored as its difference from the row above
  // ("zlib-up"): it is inflated in the browser, then drawn like a plain one.
  const COVERAGE_CLASSES = [[0.8, 0.36], [0.5, 0.22], [0.2, 0.1]];
  const BLANK_PIXEL = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
  function base64Bytes(text) {
    const s = atob(text), out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  async function gridBytes(grid) {
    const raw = base64Bytes(grid.data);
    if (grid.encoding !== "zlib-up") return raw;
    const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate"));
    const out = new Uint8Array(await new Response(stream).arrayBuffer());
    const n = grid.size;
    for (let i = n; i < out.length; i++) out[i] = (out[i] + out[i - n]) & 255;
    return out;
  }
  function coverageImage(n, bytes) {
    const image = document.createElement("canvas");
    image.width = n;
    image.height = n;
    const ctx = image.getContext("2d");
    // Let canvas resolve the coverage colour before writing the pixels.
    ctx.fillStyle = cssv("--coverage");
    ctx.fillRect(0, 0, 1, 1);
    const rgb = ctx.getImageData(0, 0, 1, 1).data;
    const pixels = ctx.createImageData(n, n);
    for (let k = 0; k < n * n; k++) {
      const b = bytes[k];
      if (b === 255) continue;
      const cls = COVERAGE_CLASSES.find(([t]) => b / 250 >= t);
      if (!cls) continue;
      const o = 4 * k;
      pixels.data[o] = rgb[0];
      pixels.data[o + 1] = rgb[1];
      pixels.data[o + 2] = rgb[2];
      pixels.data[o + 3] = Math.round(cls[1] * 255);
    }
    ctx.putImageData(pixels, 0, 0);
    return image.toDataURL();
  }
  function coverageLayer(grid) {
    const layer = L.imageOverlay(BLANK_PIXEL, grid.bounds, { interactive: false, className: "cov-overlay", alt: tr("Coverage for a handheld in the street") });
    gridBytes(grid).then((bytes) => layer.setUrl(coverageImage(grid.size, bytes)))
      .catch((err) => console.warn("coverage grid", err));
    return layer;
  }
  // A map built inside a hidden panel has no size: fitting it then centres the region in a 0 × 0
  // box. Fit now if the map is visible, otherwise as soon as its panel is shown.
  function fitWhenVisible(map, fit) {
    const host = map.getContainer();
    if (host.clientWidth && host.clientHeight) { fit(); return; }
    const watch = new ResizeObserver(() => {
      if (!host.clientWidth || !host.clientHeight) return;
      watch.disconnect();
      map.invalidateSize(false);
      fit();
    });
    watch.observe(host);
  }
  // a button under the zoom control that brings the region back into view
  function homeControl(map, fit) {
    const control = L.control({ position: "topleft" });
    control.onAdd = () => {
      const bar = L.DomUtil.create("div", "leaflet-bar mi-home");
      const button = L.DomUtil.create("a", "", bar);
      button.href = "#";
      button.setAttribute("role", "button");
      button.title = tr("Back to the region");
      button.setAttribute("aria-label", tr("Back to the region"));
      button.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11 12 4l9 7M5 10v10h5v-6h4v6h5V10" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>';
      L.DomEvent.disableClickPropagation(bar);
      L.DomEvent.on(button, "click", (ev) => { L.DomEvent.preventDefault(ev); fit(); });
      return bar;
    };
    control.addTo(map);
  }
  function addTiles(map, host) {
    host.classList.toggle("dark", isDark());
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
  }
  // A Leaflet map inside a scrolling page: on touch screens one finger scrolls the page and two
  // fingers pan and zoom the map (a hint says so); the mouse wheel zooms once the map is clicked.
  function newMap(host, { hint = true, ...options } = {}) {
    const touch = matchMedia("(pointer: coarse)").matches;
    const map = L.map(host, { zoomSnap: 1, scrollWheelZoom: false, fadeAnimation: false, dragging: !touch, ...options });
    if (location.protocol === "file:") {
      const note = L.control({ position: "bottomleft" });
      note.onAdd = () => { const d = L.DomUtil.create("div", "mi-filenote"); d.textContent = tr("Background map hidden: OpenStreetMap tiles need the page served over http(s), e.g. python3 -m http.server -d site"); return d; };
      note.addTo(map);
    }
    map.on("click", () => map.scrollWheelZoom.enable());
    host.addEventListener("mouseleave", () => map.scrollWheelZoom.disable());
    if (touch && hint) {
      const tipBox = document.createElement("div");
      tipBox.className = "map-hint";
      tipBox.setAttribute("aria-hidden", "true");
      tipBox.textContent = tr("Use two fingers to move the map");
      host.appendChild(tipBox);
      let timer;
      host.addEventListener("touchmove", (ev) => {
        if (ev.touches.length !== 1) { tipBox.classList.remove("show"); return; }
        tipBox.classList.add("show");
        clearTimeout(timer);
        timer = setTimeout(() => tipBox.classList.remove("show"), 1400);
      }, { passive: true });
    }
    return map;
  }
