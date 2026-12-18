  // ------------------------------------------------------------------ the atlas
  // One map behind the views drawn on it (home, map, repeaters). MapLibre GL is loaded from vendor/
  // the first time a map view opens; without WebGL, from a file:// page or when the library cannot
  // load, the embedded Leaflet draws the same layers. Views talk to it through atlasShow,
  // atlasFocus, atlasFilter, atlasHover, atlasReach and atlasCenter.
  const ATLAS = { kind: null, map: null, loading: null, ready: null, view: null, base: null, layers: {},
    focus: null, filter: null, hover: null, reach: null, fitted: false, markers: [], ripples: null };
  const ASSETS = JSON.parse($("#atlas")?.dataset.assets || "{}");
  const OSM = { tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], attribution: "© OpenStreetMap" };
  // key, label, on by default in Simple, in Expert
  const ATLAS_LAYERS = [
    ["cov", tr("Predicted coverage"), true, false],
    ["links", tr("Links between repeaters"), false, true],
    ["obs", tr("Observers"), false, true],
    ["measured", tr("Measured field probes"), false, false],
    ["estimated", tr("Predicted repeater positions"), false, false],
    ["relief", tr("Elevation data"), false, false],
  ];
  const located = (n) => Number.isFinite(n.lat) && Number.isFinite(n.lon) && Math.abs(n.lat) > 0.01;
  const PROBLEM = new Set(["down", "likely-down"]);
  function loadScript(src) {
    return new Promise((ok, ko) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = ok;
      s.onerror = () => ko(new Error(`${src} did not load`));
      document.head.appendChild(s);
    });
  }
  const webgl = () => { try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; } };
  function atlasEngine() {
    return (ATLAS.loading ||= (async () => {
      if (location.protocol !== "file:" && ASSETS.maplibre && webgl()) {
        try {
          await loadScript(ASSETS.maplibre);
          maplibregl.setWorkerUrl(ASSETS.worker);
          return "maplibre";
        } catch (error) { console.warn("atlas: falling back to Leaflet", error); }
      }
      return leaflet() ? "leaflet" : null;
    })());
  }
  // the Belgian vector basemap when the server has it (scripts/build_basemap.sh), else OSM rasters
  async function basemap() {
    try {
      const r = await fetch("tiles/belgium.pmtiles", { headers: { Range: "bytes=0-6" }, cache: "no-cache" });
      if (r.ok && (await r.text()).startsWith("PMTiles")) {
        await loadScript(ASSETS.pmtiles);
        maplibregl.addProtocol("pmtiles", new pmtiles.Protocol().tile);
        return "vector";
      }
    } catch { /* no basemap on this server */ }
    return "raster";
  }
  // ---------------------------------------------------------------- the data
  // Ripple frequency follows the relays of the last hour on a log scale: the busiest repeater ripples
  // once per --ripple-fast, one that relayed once per --ripple-slow; silent or failing ones stay still.
  const seconds = (name, fallback) => parseFloat(cssv(name)) || fallback;
  function phaseOf(pk) { let h = 0; for (let i = 0; i < 8; i++) h = (h * 31 + pk.charCodeAt(i)) >>> 0; return (h % 1000) / 1000; }
  function atlasData() {
    const fast = 1 / seconds("--ripple-fast", 1), slow = 1 / seconds("--ripple-slow", 4);
    const regional = D.nodes.filter((n) => n.region && located(n));
    const busiest = Math.max(1, ...regional.filter((n) => n.status === "up").map((n) => n.relays_1h || 0));
    const nodes = [], outside = [], ripples = [];
    for (const n of D.nodes) {
      if (!located(n)) continue;
      const p = { pk: n.pk, status: n.status, imp: n.importance || 0, src: n.source || "declared" };
      const f = { type: "Feature", properties: p, geometry: { type: "Point", coordinates: [n.lon, n.lat] } };
      if (!n.region) { outside.push(f); continue; }
      p.z = (PROBLEM.has(n.status) ? 2e6 : n.status === "uncertain" ? 1e6 : 0) + p.imp;
      nodes.push(f);
      const r = n.relays_1h || 0;
      if (n.status === "up" && r > 0) ripples.push([n.lon, n.lat, slow + (fast - slow) * Math.log1p(r) / Math.log1p(busiest), phaseOf(n.pk)]);
    }
    const pos = new Map(D.nodes.filter(located).map((n) => [n.pk, [n.lon, n.lat]]));
    const links = D.edges.filter((e) => pos.has(e.a) && pos.has(e.b)).map((e) => ({ type: "Feature",
      properties: { a: e.a, b: e.b, w: e.w, bridge: e.bridge ? 1 : 0 }, geometry: { type: "LineString", coordinates: [pos.get(e.a), pos.get(e.b)] } }));
    const observers = D.observers.filter((o) => Number.isFinite(o.lat) && Number.isFinite(o.lon) && !NODES.has(o.id)).map((o) => ({ type: "Feature",
      properties: { id: o.id, name: o.name }, geometry: { type: "Point", coordinates: [o.lon, o.lat] } }));
    const measured = (D.evidence_layers?.measured?.cells?.rows || []).map((c) => ({ type: "Feature",
      properties: { n: c[2], ok: c[3] }, geometry: { type: "Point", coordinates: [c[1], c[0]] } }));
    const rings = (outline) => (outline || []).map((ring) => ring.map(([la, lo]) => [lo, la]));
    const areas = Object.entries(D.areas || {}).filter(([code]) => code !== D.meta.region.code).map(([code, a]) => ({ type: "Feature",
      properties: { code, level: a.parent === D.meta.region.code ? 1 : 2 }, geometry: { type: "MultiLineString", coordinates: rings(a.outline) } }));
    const border = { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: rings(D.meta.region.outline) } };
    const fc = (features) => ({ type: "FeatureCollection", features });
    return { nodes: fc(nodes), outside: fc(outside), links: fc(links), observers: fc(observers), measured: fc(measured),
      areas: fc(areas), border: fc(D.meta.region.outline ? [border] : []), ripples, pos };
  }
  // the region's frame: its outline when it has one, else the analysis disc
  function regionBounds() {
    const reg = D.meta.region;
    let s = 90, n = -90, w = 180, e = -180;
    if (Array.isArray(reg.outline) && reg.outline.length) {
      for (const ring of reg.outline) for (const [la, lo] of ring) { s = Math.min(s, la); n = Math.max(n, la); w = Math.min(w, lo); e = Math.max(e, lo); }
    } else {
      const dLat = reg.radius_km / 111, dLon = reg.radius_km / (111 * Math.cos(reg.lat * Math.PI / 180));
      [s, n, w, e] = [reg.lat - dLat, reg.lat + dLat, reg.lon - dLon, reg.lon + dLon];
    }
    return [[w, s], [e, n]];
  }
  // room left on the map by the panels floating over it, so the region is framed in what shows
  function atlasPadding() {
    const box = $("#atlas-map").getBoundingClientRect(), pad = { top: 32, right: 32, bottom: 32, left: 32 };
    if (!box.width || !box.height) return pad;
    const covers = [...document.querySelectorAll(".panel.active .instruments > :not([hidden])")];
    if ($(".dashboard-shell").dataset.surface === "dock") covers.push($("#workspace"));
    if (drawer.open) covers.push(drawer);
    covers.push($("#atlas-legend"));   // hidden on narrow screens: a zero box, skipped below
    for (const el of covers) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height || r.right <= box.left || r.left >= box.right || r.bottom <= box.top || r.top >= box.bottom) continue;
      if (r.width > box.width * 0.6) pad.bottom = Math.max(pad.bottom, box.bottom - r.top + 16);   // a sheet over the lower part
      else if (r.left - box.left < box.right - r.right) pad.left = Math.max(pad.left, r.right - box.left + 16);
      else pad.right = Math.max(pad.right, box.right - r.left + 16);
    }
    // keep at least 40 % of the map for the region
    const squeeze = (a, b, room) => { const over = pad[a] + pad[b] - room * 0.6; if (over > 0) { const k = (room * 0.6) / (pad[a] + pad[b]); pad[a] *= k; pad[b] *= k; } };
    squeeze("left", "right", box.width);
    squeeze("top", "bottom", box.height);
    return pad;
  }
  // ---------------------------------------------------------------- colours and symbols
  function palette() {
    const c = (name) => cssv(name);
    return { paper: c("--paper"), paper2: c("--paper-2"), ink: c("--ink"), ink2: c("--ink-2"), ink3: c("--ink-3"), rule: c("--rule"),
      rule2: c("--rule-2"), green: c("--green"), brown: c("--brown"), blue: c("--blue"), signal: c("--signal"), water: c("--water") };
  }
  // the status symbols, drawn once per theme at twice the pixel density
  function statusImage(status) {
    const s = st(status), size = 32, k = size / 16, cv = document.createElement("canvas");
    cv.width = cv.height = size;
    const x = cv.getContext("2d"), col = cssv(s.color), paper = cssv("--paper");
    x.scale(k, k);
    x.lineJoin = "round";
    const halo = () => { x.lineWidth = 1.6; x.strokeStyle = paper; x.stroke(); };
    if (s.shape === "circle") { x.beginPath(); x.arc(8, 8, 4.6, 0, 7); x.fillStyle = col; x.fill(); halo(); }
    else if (s.shape === "diamond") { x.beginPath(); x.moveTo(8, 3); x.lineTo(13, 8); x.lineTo(8, 13); x.lineTo(3, 8); x.closePath(); x.fillStyle = paper; x.fill(); x.lineWidth = 1.7; x.strokeStyle = col; x.stroke(); }
    else if (s.shape === "tri") { x.beginPath(); x.moveTo(2.6, 4); x.lineTo(13.4, 4); x.lineTo(8, 13.2); x.closePath(); x.fillStyle = col; x.fill(); halo(); }
    else if (s.shape === "cross") { x.beginPath(); x.moveTo(4, 4); x.lineTo(12, 12); x.moveTo(12, 4); x.lineTo(4, 12); x.lineCap = "square"; x.lineWidth = 4.4; x.strokeStyle = paper; x.stroke(); x.lineWidth = 2.4; x.strokeStyle = col; x.stroke(); }
    else if (s.shape === "ring") { x.beginPath(); x.arc(8, 8, 4, 0, 7); x.fillStyle = paper; x.fill(); x.lineWidth = 1.6; x.strokeStyle = col; x.stroke(); }
    else { x.beginPath(); x.arc(8, 8, 2.2, 0, 7); x.fillStyle = col; x.fill(); }
    return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
  }
  function outsideImage() {
    const size = 32, cv = document.createElement("canvas");
    cv.width = cv.height = size;
    const x = cv.getContext("2d");
    x.scale(2, 2);
    x.beginPath(); x.arc(8, 8, 2.6, 0, 7); x.fillStyle = cssv("--paper"); x.fill(); x.lineWidth = 1.1; x.strokeStyle = cssv("--ink-2"); x.stroke();
    return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
  }
  // P(reach the main mesh) for a handheld in the street, in three classes of the coverage ink
  async function coverageCanvas(grid) {
    const bytes = await gridBytes(grid), n = grid.size, cv = document.createElement("canvas");
    cv.width = cv.height = n;
    const x = cv.getContext("2d");
    x.fillStyle = cssv("--coverage");
    x.fillRect(0, 0, 1, 1);
    const rgb = x.getImageData(0, 0, 1, 1).data, img = x.createImageData(n, n), alpha = isDark() ? [0.42, 0.26, 0.13] : [0.38, 0.22, 0.1];
    for (let k = 0; k < n * n; k++) {
      const b = bytes[k];
      if (b === 255) continue;
      const v = b / 250, a = v >= 0.8 ? alpha[0] : v >= 0.5 ? alpha[1] : v >= 0.2 ? alpha[2] : 0;
      if (!a) continue;
      img.data[4 * k] = rgb[0]; img.data[4 * k + 1] = rgb[1]; img.data[4 * k + 2] = rgb[2]; img.data[4 * k + 3] = Math.round(a * 255);
    }
    x.putImageData(img, 0, 0);
    return cv;
  }
  function elevationCanvas(grid) {
    const [cols, rows] = grid.size, cv = document.createElement("canvas");
    cv.width = cols; cv.height = rows;
    const x = cv.getContext("2d"), z = grid.elevation_m, min = Math.min(...z), max = Math.max(...z);
    // contour ink: darker is higher
    for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
      x.fillStyle = `color-mix(in srgb, ${cssv("--brown")} ${Math.round(100 * (z[j * cols + i] - min) / (max - min || 1))}%, transparent)`;
      x.fillRect(i, rows - j - 1, 1, 1);
    }
    return cv;
  }
  const gridCorners = (south, west, north, east) => [[west, north], [east, north], [east, south], [west, south]];
  // ---------------------------------------------------------------- MapLibre style
  function vectorBase(C) {
    const name = ["coalesce", ["get", "name:" + locale.slice(0, 2)], ["get", "name"]];
    return [
      { id: "earth", type: "fill", source: "base", "source-layer": "earth", paint: { "fill-color": C.paper } },
      { id: "urban", type: "fill", source: "base", "source-layer": "landuse", filter: ["in", ["get", "kind"], ["literal", ["residential", "urban_area", "industrial", "commercial"]]],
        paint: { "fill-color": C.paper2 } },
      { id: "water", type: "fill", source: "base", "source-layer": "water", paint: { "fill-color": C.water } },
      { id: "waterways", type: "line", source: "base", "source-layer": "physical_line", filter: ["in", ["get", "kind"], ["literal", ["river", "canal"]]],
        paint: { "line-color": C.water, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.6, 14, 2.4] } },
      { id: "roads-major", type: "line", source: "base", "source-layer": "roads", filter: ["in", ["get", "kind"], ["literal", ["highway", "major_road"]]],
        paint: { "line-color": C.rule, "line-width": ["interpolate", ["linear"], ["zoom"], 7, 0.4, 14, 2.2] } },
      { id: "roads-minor", type: "line", source: "base", "source-layer": "roads", minzoom: 12, filter: ["in", ["get", "kind"], ["literal", ["medium_road", "minor_road"]]],
        paint: { "line-color": C.rule, "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.3, 16, 1.6] } },
      { id: "buildings", type: "fill", source: "base", "source-layer": "buildings", minzoom: 14, paint: { "fill-color": C.paper2, "fill-outline-color": C.rule } },
      { id: "boundaries", type: "line", source: "base", "source-layer": "boundaries", filter: ["<=", ["get", "kind_detail"], 4],
        paint: { "line-color": C.ink2, "line-width": 0.6, "line-dasharray": [4, 2] } },
      { id: "places", type: "symbol", source: "base", "source-layer": "places", filter: ["==", ["get", "kind"], "locality"],
        layout: { "text-field": name, "text-font": ["Noto Sans Regular"], "text-size": ["interpolate", ["linear"], ["zoom"], 7, 10, 13, 13],
          "symbol-sort-key": ["get", "min_zoom"], "text-padding": 6 },
        paint: { "text-color": C.ink2, "text-halo-color": C.paper, "text-halo-width": 1.4 } },
    ];
  }
  function atlasStyle(C, data, cov, elev) {
    const geo = (d) => ({ type: "geojson", data: d });
    const sources = { nodes: geo(data.nodes), outside: geo(data.outside), links: geo(data.links), observers: geo(data.observers),
      measured: geo(data.measured), areas: geo(data.areas), border: geo(data.border), focus: geo({ type: "FeatureCollection", features: [] }),
      focuslinks: geo({ type: "FeatureCollection", features: [] }), reach: geo({ type: "FeatureCollection", features: [] }),
      veil: geo({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]] } }) };
    const layers = [{ id: "paper", type: "background", paint: { "background-color": C.paper } }];
    if (ATLAS.base === "vector") {
      sources.base = { type: "vector", url: "pmtiles://" + new URL("tiles/belgium.pmtiles", location.href).href, attribution: "© OpenStreetMap · Protomaps" };
      layers.push(...vectorBase(C));
    } else if (location.protocol !== "file:") {
      sources.osm = { type: "raster", tiles: OSM.tiles, tileSize: 256, maxzoom: 19, attribution: OSM.attribution };
      // the OSM sheet reprinted in grey on the paper: no colour of its own competes with the data inks
      layers.push({ id: "osm", type: "raster", source: "osm", paint: isDark()
        ? { "raster-saturation": -1, "raster-brightness-min": 0.92, "raster-brightness-max": 0.06, "raster-contrast": -0.2, "raster-opacity": 0.6 }
        : { "raster-saturation": -1, "raster-contrast": -0.25, "raster-brightness-min": 0.3, "raster-opacity": 0.5 } });
    }
    if (cov) {
      sources.coverage = { type: "canvas", canvas: cov, animate: false, coordinates: gridCorners(...D.coverage.grid.bounds[0], ...D.coverage.grid.bounds[1]) };
      layers.push({ id: "coverage", type: "raster", source: "coverage", paint: { "raster-opacity": 1, "raster-fade-duration": 0, "raster-resampling": "nearest" } });
    }
    if (elev) {
      const g = D.planner.terrain, [cols, rows] = g.size, [lat, lon] = g.origin, [dy, dx] = g.step;
      sources.elevation = { type: "canvas", canvas: elev, animate: false, coordinates: gridCorners(lat, lon, lat + (rows - 1) * dy, lon + (cols - 1) * dx) };
      layers.push({ id: "elevation", type: "raster", source: "elevation", paint: { "raster-opacity": 0.5, "raster-fade-duration": 0 } });
    }
    layers.push(
      { id: "areas", type: "line", source: "areas", paint: { "line-color": C.ink2, "line-opacity": ["match", ["get", "level"], 1, 0.7, 0.35],
        "line-width": ["match", ["get", "level"], 1, 0.9, 0.6], "line-dasharray": [3, 2] } },
      { id: "border", type: "line", source: "border", paint: { "line-color": C.ink, "line-width": 1.1 } },
      { id: "links", type: "line", source: "links", layout: { "line-cap": "round" },
        paint: { "line-color": ["case", ["==", ["get", "bridge"], 1], C.signal, C.ink2], "line-opacity": ["case", ["==", ["get", "bridge"], 1], 0.9, 0.32],
          "line-width": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "w"]]], 0, 0.5, 8, 2.6] } },
      { id: "measured", type: "circle", source: "measured", paint: { "circle-radius": 5, "circle-color": C.green, "circle-opacity": 0.55, "circle-stroke-color": C.paper, "circle-stroke-width": 1 } },
      { id: "observers", type: "circle", source: "observers", paint: { "circle-radius": 3.4, "circle-color": C.paper, "circle-stroke-color": C.blue, "circle-stroke-width": 1.6 } },
      { id: "outside", type: "symbol", source: "outside", layout: { "icon-image": "outside", "icon-allow-overlap": true, "icon-ignore-placement": true,
        "icon-size": ["interpolate", ["linear"], ["zoom"], 6, 0.55, 12, 0.9] } },
      { id: "nodes", type: "symbol", source: "nodes", layout: { "icon-image": ["concat", "st-", ["get", "status"]], "icon-allow-overlap": true,
        "icon-ignore-placement": true, "symbol-sort-key": ["get", "z"], "icon-size": ["interpolate", ["linear"], ["zoom"], 6, 0.62, 9, 0.85, 13, 1.15] } },
      { id: "veil", type: "fill", source: "veil", layout: { visibility: "none" }, paint: { "fill-color": C.paper, "fill-opacity": 0.72 } },
      { id: "focus-links", type: "line", source: "focuslinks", layout: { "line-cap": "round" },
        paint: { "line-color": C.ink, "line-opacity": 0.55, "line-width": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "w"]]], 0, 0.5, 8, 2.4] } },
      { id: "focus-nodes", type: "symbol", source: "focus", filter: ["!=", ["get", "ring"], 1], layout: { "icon-image": ["concat", "st-", ["get", "status"]],
        "icon-allow-overlap": true, "icon-ignore-placement": true, "symbol-sort-key": ["get", "z"], "icon-size": ["interpolate", ["linear"], ["zoom"], 6, 0.75, 13, 1.2] } },
      { id: "focus-ring", type: "circle", source: "focus", filter: ["==", ["get", "ring"], 1],
        paint: { "circle-radius": 11, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": C.ink, "circle-stroke-width": 1.6 } },
      { id: "reach-lines", type: "line", source: "reach", filter: ["==", ["geometry-type"], "LineString"],
        paint: { "line-color": C.ink, "line-width": ["+", 1, ["*", 3, ["get", "p"]]], "line-dasharray": [2, 1.5] } },
      { id: "reach-point", type: "circle", source: "reach", filter: ["==", ["geometry-type"], "Point"],
        paint: { "circle-radius": 6, "circle-color": C.ink, "circle-stroke-color": C.paper, "circle-stroke-width": 2.5 } },
    );
    const style = { version: 8, sources, layers };
    if (ATLAS.base === "vector") style.glyphs = new URL("tiles/fonts/", location.href).href + "{fontstack}/{range}.pbf";  // URL() would encode the braces
    return style;
  }
  // ---------------------------------------------------------------- ripples (WebGL)
  // One draw call for every relaying repeater: a ring grows from the node and fades, at the node's
  // own frequency (atlasData). The phase comes from the clock in the shader, so a frame costs the
  // GPU a few hundred points and the main thread nothing but a repaint.
  function rippleLayer(points) {
    let program, buffer, count = 0, uMatrix, uTime, uScale, uColor;
    const vs = `attribute vec2 a_pos; attribute vec2 a_wave; uniform mat4 u_matrix; uniform float u_time; uniform float u_scale;
      varying float v_phase; void main() { v_phase = fract(u_time * a_wave.x + a_wave.y);
      gl_Position = u_matrix * vec4(a_pos, 0.0, 1.0); gl_PointSize = (6.0 + 22.0 * v_phase) * u_scale; }`;
    const fs = `precision mediump float; uniform vec4 u_color; varying float v_phase; void main() {
      float r = length(gl_PointCoord - 0.5) * 2.0; float ring = smoothstep(0.78, 0.86, r) * (1.0 - smoothstep(0.92, 1.0, r));
      gl_FragColor = u_color * ring * (1.0 - v_phase) * 0.75; }`;
    const merc = (lon, lat) => [(lon + 180) / 360, (180 - (180 / Math.PI) * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360))) / 360];
    function upload(gl, pts) {
      const data = new Float32Array(pts.length * 4);
      pts.forEach(([lon, lat, f, o], i) => { const [x, y] = merc(lon, lat); data.set([x, y, f, o], i * 4); });
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      count = pts.length;
    }
    const layer = {
      id: "ripples", type: "custom", renderingMode: "2d",
      onAdd(map, gl) {
        const shader = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
        program = gl.createProgram();
        gl.attachShader(program, shader(gl.VERTEX_SHADER, vs));
        gl.attachShader(program, shader(gl.FRAGMENT_SHADER, fs));
        gl.linkProgram(program);
        uMatrix = gl.getUniformLocation(program, "u_matrix"); uTime = gl.getUniformLocation(program, "u_time");
        uScale = gl.getUniformLocation(program, "u_scale"); uColor = gl.getUniformLocation(program, "u_color");
        buffer = gl.createBuffer();
        upload(gl, points);
        layer.update = (pts) => { upload(gl, pts); map.triggerRepaint(); };
      },
      render(gl, args) {
        if (!count || RELIEF.paused || reducedMotion.matches) return;
        gl.useProgram(program);
        // MapLibre 5: mainMatrix projects mercator coordinates in [0, 1], which is what upload() wrote
        gl.uniformMatrix4fv(uMatrix, false, new Float32Array(args.defaultProjectionData?.mainMatrix || args.modelViewProjectionMatrix));
        gl.uniform1f(uTime, (performance.now() / 1000) % 3600);
        gl.uniform1f(uScale, devicePixelRatio * Math.min(1.25, Math.max(0.7, (ATLAS.map.getZoom() - 5) / 5)));
        const c = cssv("--green").match(/[\da-f]{2}/gi)?.map((h) => parseInt(h, 16) / 255) || [0.2, 0.4, 0.3];
        gl.uniform4f(uColor, c[0], c[1], c[2], 1);
        gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
        const pos = gl.getAttribLocation(program, "a_pos"), wave = gl.getAttribLocation(program, "a_wave");
        gl.enableVertexAttribArray(pos); gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 16, 0);
        gl.enableVertexAttribArray(wave); gl.vertexAttribPointer(wave, 2, gl.FLOAT, false, 16, 8);
        gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.drawArrays(gl.POINTS, 0, count);
      },
    };
    return layer;
  }
  // ripples need a repaint per frame: about 30 a second is smooth for rings that take 1 to 4 s
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  let rippleClock = 0;
  function rippleLoop() {
    cancelAnimationFrame(rippleClock);
    let last = 0;
    const tick = (now) => {
      const map = ATLAS.map;
      if (!map || ATLAS.kind !== "maplibre" || !ATLAS.view || RELIEF.paused || reducedMotion.matches || document.hidden || $("#atlas").classList.contains("is-relief")) { rippleClock = 0; return; }
      if (now - last > 32) { last = now; map.triggerRepaint(); }
      rippleClock = requestAnimationFrame(tick);
    };
    rippleClock = requestAnimationFrame(tick);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) rippleLoop(); });
  // ---------------------------------------------------------------- building the map
  async function atlasBuild() {
    const kind = await atlasEngine();
    ATLAS.kind = kind;
    if (!kind) { $("#atlas-map").innerHTML = tr('<p class="cap map-missing">The map library did not load.</p>'); return; }
    if (kind === "leaflet") return leafletBuild();
    ATLAS.base = await basemap();
    const data = atlasData();
    ATLAS.data = data;
    const C = palette();
    const cov = D.coverage?.ok ? await coverageCanvas(D.coverage.grid).catch(() => null) : null;
    const map = new maplibregl.Map({
      container: "atlas-map", style: atlasStyle(C, data, cov, null), bounds: regionBounds(), fitBoundsOptions: { padding: atlasPadding() },
      attributionControl: false, dragRotate: false, pitchWithRotate: false, touchPitch: false, maxZoom: 16, minZoom: 5,
      renderWorldCopies: false, fadeDuration: 0,
    });
    map.touchZoomRotate.disableRotation();
    atlasImages(map);
    ATLAS.map = map;
    map.addControl(new maplibregl.ScaleControl({ unit: "metric", maxWidth: 110 }), "bottom-left");
    await new Promise((ok) => map.once("load", ok));
    map.addLayer(ATLAS.ripples = rippleLayer(data.ripples), "nodes");
    atlasEvents(map);
    atlasCredit();
  }
  // status symbols are drawn on demand in the current theme's inks (and again after a new style)
  function atlasImages(map) {
    map.on("styleimagemissing", ({ id }) => {
      if (map.hasImage(id)) return;
      if (id === "outside") map.addImage(id, outsideImage(), { pixelRatio: 2 });
      else if (id.startsWith("st-")) map.addImage(id, statusImage(id.slice(3)), { pixelRatio: 2 });
    });
  }
  function atlasCredit() {
    const base = ATLAS.kind === "maplibre" && ATLAS.base === "vector" ? "© OpenStreetMap · Protomaps" : location.protocol === "file:" ? "" : "© OpenStreetMap";
    $("#atlas-credit").innerHTML = base ? `<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">${esc(base)}</a>` : "";
  }
  function nodeTip(n) {
    return `<b class="tip-name">${esc(n.name)}</b>${row(tr("State"), `${glyph(n.status)} ${esc(st(n.status).label)}`)}${row(tr("Last relay"), ago(n.gap_h))}${row(tr("Relays in the last hour"), fmt(n.relays_1h || 0, 0))}${n.up7 == null ? "" : row(tr("Available, last 7 days"), pct(n.up7, n.up7 > 0.99 && n.up7 < 1 ? 1 : 0))}`;
  }
  function atlasEvents(map) {
    const nodeLayers = ["focus-nodes", "nodes", "outside"];
    let hovered = null;
    map.on("mousemove", (ev) => {
      const hit = map.queryRenderedFeatures(ev.point, { layers: nodeLayers.filter((id) => map.getLayoutProperty(id, "visibility") !== "none") })[0];
      const pk = hit?.properties.pk || null;
      map.getCanvas().style.cursor = pk ? "pointer" : ATLAS.view === "map" ? "crosshair" : "";
      if (pk !== hovered) { hovered = pk; if (!pk) hideTip(); }
      const n = pk && NODES.get(pk);
      if (n) showTip(ev.originalEvent, nodeTip(n));
      else if (!pk) {
        const o = map.queryRenderedFeatures(ev.point, { layers: ["observers"].filter((id) => map.getLayoutProperty(id, "visibility") !== "none") })[0];
        if (o) showTip(ev.originalEvent, `<b>${esc(o.properties.name)}</b>${row(tr("Observer"), esc(OBS.get(o.properties.id)?.iata || ""))}`);
        else hideTip();
      }
    });
    map.getCanvas().addEventListener("mouseleave", () => { hovered = null; hideTip(); });
    map.on("click", (ev) => {
      const box = [[ev.point.x - 6, ev.point.y - 6], [ev.point.x + 6, ev.point.y + 6]];
      const hit = map.queryRenderedFeatures(box, { layers: nodeLayers.filter((id) => map.getLayoutProperty(id, "visibility") !== "none") })[0];
      if (hit) { hideTip(); openNode(hit.properties.pk); return; }
      if (ATLAS.view === "map") reachCheck(ev.lngLat.lat, ev.lngLat.lng);
    });
    map.on("movestart", hideTip);
  }
  // ---------------------------------------------------------------- per view
  // home: coverage and repeaters; map: the layer switches (kept in the URL); repeaters: the table's
  // repeaters over a plain sheet
  function layerOn(key) {
    const def = ATLAS_LAYERS.find((l) => l[0] === key);
    if (ATLAS.view === "home") return key === "cov";
    if (ATLAS.view === "repeaters") return false;
    return route.params[key] ? route.params[key] === "1" : mode === "simple" ? def[2] : def[3];
  }
  async function atlasApply() {
    const map = ATLAS.map;
    if (!map) return;
    if (ATLAS.kind === "leaflet") return leafletApply();
    const vis = (id, on) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
    if (layerOn("relief") && !map.getSource("elevation") && D.planner?.terrain) {
      const g = D.planner.terrain, [cols, rows] = g.size, [lat, lon] = g.origin, [dy, dx] = g.step;
      map.addSource("elevation", { type: "canvas", canvas: elevationCanvas(g), animate: false, coordinates: gridCorners(lat, lon, lat + (rows - 1) * dy, lon + (cols - 1) * dx) });
      map.addLayer({ id: "elevation", type: "raster", source: "elevation", paint: { "raster-opacity": 0.5, "raster-fade-duration": 0 } }, "areas");
    }
    vis("coverage", layerOn("cov"));
    vis("elevation", layerOn("relief"));
    vis("links", layerOn("links"));
    vis("observers", layerOn("obs"));
    vis("measured", layerOn("measured"));
    vis("outside", ATLAS.view === "map" && mode === "expert" || ATLAS.view === "repeaters" && route.params.scope === "all");
    map.setFilter("nodes", layerOn("estimated") ? null : ["!=", ["get", "src"], "predicted"]);
    atlasOverlay();
    atlasLegend();
    atlasLayerSwitches();
  }
  // the veil and what stands above it: the opened repeater with its links and neighbours, or the
  // repeaters the table keeps, or the one under the pointer in the table
  function atlasOverlay() {
    const map = ATLAS.map;
    if (!map || ATLAS.kind !== "maplibre") return leafletOverlay();
    if (!map.getSource("focus")) return;   // the style is still loading: atlasApply draws this once it is in
    const pos = ATLAS.data.pos, feat = (pk, extra = {}) => {
      const n = NODES.get(pk);
      return n && pos.has(pk) ? { type: "Feature", properties: { pk, status: n.status, z: (PROBLEM.has(n.status) ? 2e6 : 0) + (n.importance || 0), ...extra }, geometry: { type: "Point", coordinates: pos.get(pk) } } : null;
    };
    let nodes = [], links = [];
    if (ATLAS.focus && pos.has(ATLAS.focus)) {
      const near = (NEIGH.get(ATLAS.focus) || []).filter((x) => pos.has(x.pk));
      nodes = [...near.map((x) => feat(x.pk)), feat(ATLAS.focus), feat(ATLAS.focus, { ring: 1 })];
      links = near.map((x) => ({ type: "Feature", properties: { w: x.w }, geometry: { type: "LineString", coordinates: [pos.get(ATLAS.focus), pos.get(x.pk)] } }));
    } else if (ATLAS.filter) {
      nodes = [...ATLAS.filter].map((pk) => feat(pk));
    }
    if (ATLAS.hover && ATLAS.hover !== ATLAS.focus) nodes.push(feat(ATLAS.hover), feat(ATLAS.hover, { ring: 1 }));
    map.getSource("focus").setData({ type: "FeatureCollection", features: nodes.filter(Boolean) });
    map.getSource("focuslinks").setData({ type: "FeatureCollection", features: links });
    map.setLayoutProperty("veil", "visibility", ATLAS.focus && pos.has(ATLAS.focus) || ATLAS.filter ? "visible" : "none");
  }
  // ---------------------------------------------------------------- legend and switches
  function atlasLegend() {
    const counts = {};
    for (const n of D.nodes) if (n.region && n.status !== "retired") counts[n.status] = (counts[n.status] || 0) + 1;
    const statuses = Object.keys(STATUS).filter((s) => counts[s]);
    const items = statuses.map((s) => `<li>${glyph(s, 13)}<span>${esc(st(s).label)}</span><data value="${counts[s]}">${fmt(counts[s], 0)}</data></li>`).join("");
    const cov = layerOn("cov") && D.coverage?.ok ? `<li class="cov-key"><span class="cov-swatch"><i class="cov-hi"></i><i class="cov-mid"></i><i class="cov-lo"></i></span><span>${esc(tr("Handheld in the street reaches the mesh: 80%, 50%, 20%"))}</span></li>` : "";
    const links = layerOn("links") ? `<li><i class="link-key"></i><span>${esc(tr("Link seen in packet paths"))}</span></li><li><i class="link-key bridge"></i><span>${esc(tr("Bridge: the only link holding part of the mesh"))}</span></li>` : "";
    const ripple = ATLAS.kind === "maplibre" && !reducedMotion.matches ? `<li><i class="ripple-key"></i><span>${esc(tr("Ripples: relays in the last hour, faster when busier"))}</span></li>` : "";
    $("#atlas-legend").innerHTML = `<ul>${items}</ul><ul class="atlas-legend-notes">${ripple}${cov}${links}</ul>`;
    const up = counts.up || 0, total = statuses.reduce((a, s) => a + counts[s], 0);
    $("#atlas-summary").textContent = tr`${up} of ${total} repeaters relay normally. Open the Repeaters view for the full list.`;
  }
  function atlasLayerSwitches() {
    const box = $("#atlas-layers");
    box.hidden = ATLAS.view !== "map";
    if (box.hidden) return;
    const avail = { cov: D.coverage?.ok, measured: (D.evidence_layers?.measured?.cells?.rows || []).length, relief: D.planner?.terrain,
      estimated: D.nodes.some((n) => n.source === "predicted"), links: true, obs: D.observers.length };
    // open beside a wide map, folded over a phone's map strip; after that the reader's choice holds
    if (!box.dataset.drawn) { box.open = matchMedia("(min-width: 1024px)").matches; box.dataset.drawn = "1"; }
    box.innerHTML = `<summary>${esc(tr("Layers"))}</summary><div class="layer-list" role="group" aria-label="${esc(tr("Layers"))}">` + ATLAS_LAYERS.filter(([key]) => avail[key]).map(([key, label]) =>
      `<label><input type="checkbox" data-layer="${key}"${layerOn(key) ? " checked" : ""}> ${esc(label)}</label>`).join("") + "</div>";
    box.onchange = (ev) => {
      const key = ev.target.dataset.layer, def = ATLAS_LAYERS.find((l) => l[0] === key), on = ev.target.checked;
      setParams({ [key]: on === (mode === "simple" ? def[2] : def[3]) ? "" : on ? "1" : "0" });
      atlasApply();
    };
  }
  // ---------------------------------------------------------------- camera and motion
  function atlasFit(animate = true) {
    const map = ATLAS.map;
    if (!map) return;
    if (ATLAS.kind === "leaflet") { const [[w, s], [e, n]] = regionBounds(); map.fitBounds([[s, w], [n, e]], { padding: [24, 24] }); return; }
    map.fitBounds(regionBounds(), { padding: atlasPadding(), animate, duration: animate ? 450 : 0 });
  }
  function syncMotion() {
    const button = $("#motion-toggle"), still = RELIEF.paused;
    button.hidden = reducedMotion.matches;
    button.title = still ? tr("Play animation") : tr("Pause animation");
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-pressed", String(still));
    button.querySelector("path").setAttribute("d", still ? "M7 4v16l12-8z" : "M9 5v14m6-14v14");
  }
  function atlasControls() {
    const map = ATLAS.map;
    $("#closer").disabled = $("#farther").disabled = false;
    $("#closer").onclick = () => map?.zoomIn();
    $("#farther").onclick = () => map?.zoomOut();
    $("#recenter").onclick = () => atlasFit();
    $("#motion-toggle").onclick = () => {
      RELIEF.paused = !RELIEF.paused;
      prefs.set("motion", RELIEF.paused ? "paused" : "on");
      syncMotion();
      rippleLoop();
      ATLAS.map?.triggerRepaint?.();
    };
    syncMotion();
  }
  RELIEF.paused = prefs.get("motion") === "paused";
  reducedMotion.addEventListener?.("change", () => { syncMotion(); rippleLoop(); if (ATLAS.view) atlasLegend(); });
  // ---------------------------------------------------------------- the views' entry points
  function atlasShow(view) {
    ATLAS.view = view;
    if (view !== "repeaters") ATLAS.filter = ATLAS.hover = null;
    ATLAS.ready ||= atlasBuild();
    ATLAS.ready.then(() => {
      if (ATLAS.view !== view) return;
      ATLAS.map?.resize?.();
      ATLAS.map?.invalidateSize?.();
      atlasApply();
      if (!ATLAS.fitted) { atlasFit(false); ATLAS.fitted = true; }
      homeStageApply();       // the relief on home when chosen, else the camera buttons drive the map
      rippleLoop();
    });
  }
  function atlasHide() {
    ATLAS.view = null;
    RELIEF.stop?.();
    $("#atlas").classList.remove("is-relief");
    hideTip();
  }
  function atlasFocus(pk) {
    ATLAS.focus = pk;
    if (!ATLAS.map) return;
    atlasOverlay();
    const at = pk && ATLAS.data?.pos.get(pk);
    if (at && ATLAS.view) {
      if (ATLAS.kind === "leaflet") ATLAS.map.flyTo([at[1], at[0]], Math.max(ATLAS.map.getZoom(), 11));
      else ATLAS.map.easeTo({ center: at, zoom: Math.max(ATLAS.map.getZoom(), 10.5), padding: atlasPadding(), duration: reducedMotion.matches ? 0 : 600 });
    }
  }
  function atlasFilter(pks) { ATLAS.filter = pks; if (ATLAS.map) atlasOverlay(); }
  function atlasHover(pk) { if (ATLAS.hover === pk) return; ATLAS.hover = pk; if (ATLAS.map) atlasOverlay(); }
  function atlasCenter(lat, lon, zoom) {
    const map = ATLAS.map;
    if (!map) return;
    if (ATLAS.kind === "leaflet") map.setView([lat, lon], Math.max(map.getZoom(), zoom));
    else map.easeTo({ center: [lon, lat], zoom: Math.max(map.getZoom(), zoom), padding: atlasPadding(), duration: reducedMotion.matches ? 0 : 500 });
  }
  // a pin at the point and dashed lines to the repeaters most likely to answer
  function atlasReach(last) {
    ATLAS.reach = last;
    const map = ATLAS.map;
    if (!map || !last) return;
    if (ATLAS.kind === "leaflet") return leafletReach();
    if (!map.getSource("reach")) return;
    const [lat, lon] = last.point, where = new Map(reachModel().nodes.map((n) => [n.pk, [n.lon, n.lat]]));
    const lines = last.r.best.filter((b) => where.has(b.pk)).map((b) => ({ type: "Feature", properties: { p: b.p }, geometry: { type: "LineString", coordinates: [[lon, lat], where.get(b.pk)] } }));
    map.getSource("reach").setData({ type: "FeatureCollection", features: [...lines, { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [lon, lat] } }] });
    ATLAS.reachLabel?.remove();
    const label = document.createElement("div");
    label.className = "reach-label";
    label.innerHTML = `<b>${pct(last.r.p)}</b> ${esc(verdict(last.r.p))}`;
    ATLAS.reachLabel = new maplibregl.Marker({ element: label, anchor: "bottom", offset: [0, -10] }).setLngLat([lon, lat]).addTo(map);
  }
  // a new report or a new theme: data and inks are redrawn, the camera stays
  async function atlasRefresh() {
    const map = ATLAS.map;
    if (!map) return;
    if (ATLAS.kind === "leaflet") { leafletBuild(true); return; }
    const data = ATLAS.data = atlasData(), cov = D.coverage?.ok ? await coverageCanvas(D.coverage.grid).catch(() => null) : null;
    map.setStyle(atlasStyle(palette(), data, cov, null), { diff: false });
    await new Promise((ok) => map.once("style.load", ok));
    map.addLayer(ATLAS.ripples = rippleLayer(data.ripples), "nodes");
    atlasApply();
    if (ATLAS.reach) atlasReach(ATLAS.reach);
  }
  // ---------------------------------------------------------------- Leaflet fallback
  // The same layers without ripples, for browsers without WebGL and pages opened from disk.
  const LF = { groups: {}, overlay: null };
  function leafletBuild(rebuild = false) {
    const host = $("#atlas-map");
    if (ATLAS.map && !rebuild) return;
    const view = ATLAS.map && rebuild ? [ATLAS.map.getCenter(), ATLAS.map.getZoom()] : null;
    if (ATLAS.map) ATLAS.map.remove();
    host.innerHTML = "";
    const map = ATLAS.map = newMap(host, { zoomSnap: 0.25, hint: false, scrollWheelZoom: true, dragging: true, zoomControl: false, attributionControl: false });
    if (location.protocol !== "file:") { addTiles(map, host); map.attributionControl?.remove(); }
    const data = ATLAS.data = atlasData();
    const canvas = L.canvas({ padding: 0.5 });
    const g = LF.groups = { cov: D.coverage?.ok ? coverageLayer(D.coverage.grid) : null, relief: D.planner?.terrain ? terrainLayer(D.planner.terrain) : null,
      links: L.layerGroup(), obs: L.layerGroup(), measured: L.layerGroup(), nodes: L.layerGroup(), estimated: L.layerGroup(), outside: L.layerGroup(), areas: L.layerGroup() };
    const ink2 = cssv("--ink-2"), signal = cssv("--signal");
    for (const f of data.areas.features) L.polyline(f.geometry.coordinates.map((r) => r.map(([lo, la]) => [la, lo])), { renderer: canvas, color: ink2, weight: 0.8, dashArray: "3 3", opacity: 0.6, interactive: false }).addTo(g.areas);
    for (const f of data.border.features) L.polyline(f.geometry.coordinates.map((r) => r.map(([lo, la]) => [la, lo])), { renderer: canvas, color: cssv("--ink"), weight: 1.2, interactive: false }).addTo(g.areas);
    for (const f of data.links.features) {
      const [[lo1, la1], [lo2, la2]] = f.geometry.coordinates, w = f.properties.w;
      L.polyline([[la1, lo1], [la2, lo2]], { renderer: canvas, color: f.properties.bridge ? signal : ink2, weight: 0.6 + Math.log1p(w) / 3, opacity: f.properties.bridge ? 0.9 : 0.32, interactive: false }).addTo(g.links);
    }
    for (const f of data.measured.features) L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], { renderer: canvas, radius: 5, color: cssv("--green"), fillOpacity: 0.55, weight: 1 }).addTo(g.measured);
    for (const f of data.observers.features) L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], { renderer: canvas, radius: 3.4, color: cssv("--blue"), fillColor: cssv("--paper"), fillOpacity: 1, weight: 1.6 })
      .bindTooltip(esc(f.properties.name), { className: "mi-tip" }).addTo(g.obs);
    for (const f of data.outside.features) L.circleMarker([f.geometry.coordinates[1], f.geometry.coordinates[0]], { renderer: canvas, radius: 2.6, color: ink2, fillColor: cssv("--paper"), fillOpacity: 1, weight: 1 })
      .on("click", () => openNode(f.properties.pk)).addTo(g.outside);
    for (const f of [...data.nodes.features].sort((a, b) => a.properties.z - b.properties.z)) {
      const n = NODES.get(f.properties.pk), s = st(n.status);
      const icon = L.divIcon({ className: "mi-node", html: shapeSvg(s.shape, cssv(s.color), false, 14), iconSize: [14, 14], iconAnchor: [7, 7] });
      const marker = L.marker([n.lat, n.lon], { icon, keyboard: false, title: `${n.name} · ${s.label}` });
      marker.bindTooltip(nodeTip(n), { className: "mi-tip", direction: "top", offset: [0, -8] });
      bindNodeMarker(marker, n).addTo(n.source === "predicted" ? g.estimated : g.nodes);
    }
    g.areas.addTo(map);
    LF.overlay = L.layerGroup().addTo(map);
    LF.reach = L.layerGroup().addTo(map);
    map.on("click", (ev) => { if (ATLAS.view === "map") reachCheck(ev.latlng.lat, ev.latlng.lng); });
    if (view) map.setView(...view); else { const [[w, s], [e, n]] = regionBounds(); map.fitBounds([[s, w], [n, e]], { padding: [24, 24] }); }
    L.control.scale({ imperial: false, position: "bottomleft" }).addTo(map);
    atlasCredit();
    if (rebuild) atlasApply();
  }
  function leafletApply() {
    const map = ATLAS.map, g = LF.groups;
    const set = (layer, on) => { if (!layer) return; if (on && !map.hasLayer(layer)) layer.addTo(map); if (!on && map.hasLayer(layer)) map.removeLayer(layer); };
    set(g.cov, layerOn("cov")); set(g.relief, layerOn("relief")); set(g.links, layerOn("links")); set(g.obs, layerOn("obs"));
    set(g.measured, layerOn("measured")); set(g.nodes, true); set(g.estimated, layerOn("estimated"));
    set(g.outside, ATLAS.view === "map" && mode === "expert" || ATLAS.view === "repeaters" && route.params.scope === "all");
    g.cov?.bringToBack?.();
    leafletOverlay();
    atlasLegend();
    atlasLayerSwitches();
  }
  function leafletOverlay() {
    if (ATLAS.kind !== "leaflet" || !LF.overlay) return;
    LF.overlay.clearLayers();
    const ring = (pk, weight = 1.6) => { const n = NODES.get(pk); if (n && located(n)) L.circleMarker([n.lat, n.lon], { radius: 11, color: cssv("--ink"), weight, fill: false, interactive: false }).addTo(LF.overlay); };
    if (ATLAS.focus) {
      const n = NODES.get(ATLAS.focus);
      if (n && located(n)) for (const x of NEIGH.get(ATLAS.focus) || []) { const m = NODES.get(x.pk); if (m && located(m)) L.polyline([[n.lat, n.lon], [m.lat, m.lon]], { color: cssv("--ink"), weight: 1 + Math.log1p(x.w) / 3, opacity: 0.85, interactive: false }).addTo(LF.overlay); }
      ring(ATLAS.focus);
    } else if (ATLAS.filter && ATLAS.filter.size <= 80) for (const pk of ATLAS.filter) ring(pk, 1);
    if (ATLAS.hover) ring(ATLAS.hover, 2.2);
  }
  function leafletReach() {
    LF.reach.clearLayers();
    const last = ATLAS.reach, [lat, lon] = last.point, where = new Map(reachModel().nodes.map((n) => [n.pk, [n.lat, n.lon]]));
    for (const b of last.r.best) if (where.has(b.pk)) L.polyline([[lat, lon], where.get(b.pk)], { color: cssv("--ink"), weight: 1 + 3 * b.p, dashArray: "6 5", interactive: false }).addTo(LF.reach);
    L.circleMarker([lat, lon], { radius: 6, color: cssv("--paper"), weight: 2.5, fillColor: cssv("--ink"), fillOpacity: 1, interactive: false }).addTo(LF.reach)
      .bindTooltip(`<b>${pct(last.r.p)}</b> ${esc(verdict(last.r.p))}`, { permanent: true, direction: "top", offset: [0, -8], className: "mi-tip reach-tip" });
  }
