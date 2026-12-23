// A small map inside a view (prefixes, planner, wardriving, packets): the MapLibre replacement of
// the Leaflet helpers of web/js/20-map.js. MapLibre and the basemap come from the atlas (vendor/,
// loaded once). A view hands its data over in named groups of points, lines and boxes; each group is
// one GeoJSON source and stacks above the groups set before it. Nothing here knows React.
//
// Like the old maps inside a scrolling page: the wheel zooms once the map is clicked, one finger
// scrolls the page on a touch screen and two move the map (a hint says so). A hidden map is framed
// as soon as it gets a size.
import { tr } from "../i18n";
import { basemapStyle, coverageCanvas, elevationCanvas, gridCorners, maplibre, palette, regionBounds, statusImage } from "./atlas";
import { cssv, esc, outerRings, pointerTip, reducedMotion } from "./shared";

/** A colour: a theme property ("--s1") read in the current theme, or any CSS colour as is. */
const ink = (c, fallback) => (!c ? fallback : c.startsWith("--") ? cssv(c) : c);

/**
 * The region's edge as line features: its outline when it has one, else its analysis disc.
 * @param {{lat: number, lon: number, radius_km: number, outline?: [number, number][][]}} reg
 * @param {object} [style] line style merged into each feature (color, width, opacity, dash)
 */
export function regionEdge(reg, style = {}) {
  if (Array.isArray(reg.outline) && reg.outline.length) return (reg.outline.length > 1 ? outerRings(reg.outline) : reg.outline).map((ring) => ({ type: "line", path: ring, ...style }));
  const dLat = reg.radius_km / 111, dLon = reg.radius_km / (111 * Math.cos((reg.lat * Math.PI) / 180));
  const path = Array.from({ length: 65 }, (_, k) => [reg.lat + dLat * Math.cos((k * Math.PI) / 32), reg.lon + dLon * Math.sin((k * Math.PI) / 32)]);
  return [{ type: "line", path, ...style }];
}

// one feature of a view as GeoJSON, its inks resolved in the current theme
function geo(f) {
  if (f.type === "line") {
    return { type: "Feature", geometry: { type: "LineString", coordinates: f.path.map(([la, lo]) => [lo, la]) },
      properties: { color: ink(f.color, cssv("--ink-2")), width: f.width ?? 1.5, opacity: f.opacity ?? 1, dash: f.dash ? f.dash.join(" ") : "" } };
  }
  const base = { ...(f.id != null && { id: String(f.id) }), ...(f.tip && { tip: f.tip }) };
  if (f.type === "box") {
    const ring = [[f.west, f.south], [f.east, f.south], [f.east, f.north], [f.west, f.north], [f.west, f.south]];
    return { type: "Feature", geometry: { type: "Polygon", coordinates: [ring] },
      properties: { ...base, fill: ink(f.fill, "rgba(0,0,0,0)"), fillOpacity: f.fillOpacity ?? 0, color: ink(f.color, cssv("--ink")),
        width: f.width ?? 0, opacity: f.opacity ?? 1, dash: f.dash ? f.dash.join(" ") : "" } };
  }
  const icon = f.status ? "st-" + f.status : f.pin ? `pin|${f.pin.color || "--s1"}|${f.pin.square ? 1 : 0}|${f.pin.text ?? ""}` : null;
  return { type: "Feature", geometry: { type: "Point", coordinates: [f.lon, f.lat] },
    properties: { ...base, ...(icon && { icon }), radius: f.radius ?? 5, color: ink(f.color, cssv("--surface")), weight: f.weight ?? 1.5,
      opacity: f.opacity ?? 1, fill: ink(f.fill, cssv("--s1")), fillOpacity: f.fillOpacity ?? 1 } };
}

// a numbered pin (a planned site), drawn at twice the pixel density in the theme's inks
function pinImage(id) {
  const [, color, square, text] = id.split("|"), size = 44, cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const x = cv.getContext("2d");
  x.scale(2, 2);
  x.beginPath();
  if (square === "1") x.roundRect(2, 2, 18, 18, 4); else x.arc(11, 11, 9, 0, 7);
  x.fillStyle = ink(color);
  x.fill();
  x.lineWidth = 2;
  x.strokeStyle = cssv("--page");
  x.stroke();
  if (text) {
    x.fillStyle = cssv("--page");
    x.font = `700 11px ${cssv("--sans")}`;
    x.textAlign = "center";
    x.textBaseline = "middle";
    x.fillText(text, 11, 11.5);
  }
  return { width: size, height: size, data: x.getImageData(0, 0, size, size).data };
}

const ICONS = { plus: "M12 5v14M5 12h14", minus: "M5 12h14", home: "M3 11 12 4l9 7M5 10v10h5v-6h4v6h5V10" };
function tool(bar, icon, label, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[icon]}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
  b.addEventListener("click", onClick);
  bar.appendChild(b);
}

/**
 * Build a mini-map in `container` (positioned, sized by the view).
 * opts: region (report.meta.region: the frame and "Back to the region"), onFeature(id) (a click on a
 * feature that has an id), onPoint(lat, lon) (a click elsewhere), onError(error) (MapLibre did not load).
 * Features: {type: "point", lat, lon, id?, tip?, status? | pin?: {text, color, square?}, radius?, color?,
 * weight?, opacity?, fill?, fillOpacity?} · {type: "line", path: [lat, lon][], color?, width?, opacity?,
 * dash? (in line widths)} · {type: "box", south, west, north, east, id?, tip?, fill?, fillOpacity?, color?,
 * width?, opacity?, dash?}. Colours are theme properties ("--s1") or CSS colours; a tip is HTML.
 * @param {HTMLElement} container
 * @param {{region: {lat: number, lon: number, radius_km: number, outline?: [number, number][][]}, onFeature?: (id: string) => void,
 *   onPoint?: (lat: number, lon: number) => void, onError?: (error: unknown) => void}} opts
 */
export function createMiniMap(container, { region, onFeature, onPoint, onError }) {
  const S = { map: null, base: null, groups: new Map(), images: new Map(), camera: null, live: false, dead: false };
  const host = document.createElement("div");
  host.className = "atlas-map";
  container.appendChild(host);
  const tip = pointerTip(container);
  const credit = document.createElement("div");
  credit.className = "atlas-credit";
  credit.style.right = "8px";   // the inset for Merle's button is for the full-page atlas
  container.appendChild(credit);
  const bar = document.createElement("div");
  bar.className = "minimap-tools";
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", tr("Map controls"));
  tool(bar, "plus", tr("Zoom in"), () => S.map?.zoomIn());
  tool(bar, "minus", tr("Zoom out"), () => S.map?.zoomOut());
  tool(bar, "home", tr("Back to the region"), () => handle.fit());
  container.appendChild(bar);
  const motion = reducedMotion();
  const touch = matchMedia("(pointer: coarse)").matches;
  const onKey = (ev) => { if (ev.key === "Escape") tip.hide(); };
  document.addEventListener("keydown", onKey);

  // one finger scrolls the page: say how to move the map instead
  let hint = null, hintTimer = 0;
  if (touch) {
    hint = document.createElement("div");
    hint.className = "minimap-hint";
    hint.setAttribute("aria-hidden", "true");
    hint.textContent = tr("Use two fingers to move the map");
    container.appendChild(hint);
    host.addEventListener("touchmove", (ev) => {
      hint.classList.toggle("show", ev.touches.length === 1);
      clearTimeout(hintTimer);
      hintTimer = setTimeout(() => hint.classList.remove("show"), 1400);
    }, { passive: true });
  }

  // ---- groups and images
  const layerIds = (map) => (map.getStyle()?.layers || []).map((l) => l.id);
  function drawGroup(name) {
    const map = S.map, id = "g:" + name, features = S.groups.get(name).map(geo);
    const fc = { type: "FeatureCollection", features };
    if (map.getSource(id)) map.getSource(id).setData(fc);
    else {
      map.addSource(id, { type: "geojson", data: fc });
      map.addLayer({ id: id + ":fill", type: "fill", source: id, filter: ["==", ["geometry-type"], "Polygon"],
        paint: { "fill-color": ["get", "fill"], "fill-opacity": ["get", "fillOpacity"] } });
      map.addLayer({ id: id + ":circle", type: "circle", source: id, filter: ["all", ["==", ["geometry-type"], "Point"], ["!", ["has", "icon"]]],
        paint: { "circle-radius": ["get", "radius"], "circle-color": ["get", "fill"], "circle-opacity": ["get", "fillOpacity"],
          "circle-stroke-color": ["get", "color"], "circle-stroke-width": ["get", "weight"], "circle-stroke-opacity": ["get", "opacity"] } });
      map.addLayer({ id: id + ":icon", type: "symbol", source: id, filter: ["has", "icon"],
        layout: { "icon-image": ["get", "icon"],
          // a state shrinks as the map takes in more of the country; a numbered pin keeps its size
          "icon-size": ["interpolate", ["linear"], ["zoom"], 6.5, ["case", ["==", ["slice", ["get", "icon"], 0, 3], "pin"], 1, 0.55], 10, 1], "icon-allow-overlap": true, "icon-ignore-placement": true } });
    }
    // a line layer per dash pattern (MapLibre draws one pattern per layer well), under the points
    for (const dash of new Set(features.filter((f) => f.geometry.type !== "Point").map((f) => f.properties.dash))) {
      const lid = `${id}:line:${dash}`;
      if (map.getLayer(lid)) continue;
      map.addLayer({ id: lid, type: "line", source: id,
        filter: ["all", ["!=", ["geometry-type"], "Point"], ["==", ["get", "dash"], dash], [">", ["get", "width"], 0]],
        layout: { "line-cap": dash ? "butt" : "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": ["get", "width"], "line-opacity": ["get", "opacity"],
          ...(dash && { "line-dasharray": dash.split(" ").map(Number) }) } }, id + ":circle");
    }
  }
  async function drawImage(kind) {
    const map = S.map, id = "img:" + kind, data = S.images.get(kind);
    if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource(id)) map.removeSource(id);
    if (!data) return;
    const canvas = kind === "coverage" ? await coverageCanvas(data).catch(() => null) : elevationCanvas(data);
    if (!canvas || S.dead || S.images.get(kind) !== data || map.getSource(id)) return;
    let corners;
    if (kind === "coverage") corners = gridCorners(...data.bounds[0], ...data.bounds[1]);
    else {
      const [cols, rows] = data.size, [lat, lon] = data.origin, [dy, dx] = data.step;
      corners = gridCorners(lat, lon, lat + (rows - 1) * dy, lon + (cols - 1) * dx);
    }
    map.addSource(id, { type: "canvas", canvas, animate: false, coordinates: corners });
    // images lie under every group
    map.addLayer({ id, type: "raster", source: id, paint: { "raster-opacity": kind === "coverage" ? 1 : 0.5, "raster-fade-duration": 0 } },
      layerIds(map).find((l) => l.startsWith("g:")));
  }
  // live: the style is in, so a group or an image set now is drawn at once
  const drawAll = async () => {
    for (const name of S.groups.keys()) drawGroup(name);
    S.live = true;
    await Promise.all([...S.images.keys()].map(drawImage));
  };

  // ---- camera: a hidden map (0 × 0) is framed once it has a size (fitWhenVisible)
  let watch = null;
  function settle() {
    if (!S.map || !S.camera) return;
    if (!container.clientWidth || !container.clientHeight) {
      if (!watch) {
        watch = new ResizeObserver(() => {
          if (!container.clientWidth || !container.clientHeight) return;
          watch.disconnect();
          watch = null;
          S.map?.resize();
          settle();
        });
        watch.observe(container);
      }
      return;
    }
    const move = S.camera;
    S.camera = null;
    move(S.map);
  }
  const frameRegion = (animate) => (map) => map.fitBounds(regionBounds(region), { padding: 16, animate: animate && !motion.matches });
  S.camera = frameRegion(false);

  // ---- events
  const hits = (map, point, pad) => {
    const box = pad ? [[point.x - pad, point.y - pad], [point.x + pad, point.y + pad]] : point;
    const layers = layerIds(map).filter((l) => l.startsWith("g:") && !l.includes(":line:"));
    return map.queryRenderedFeatures(box, { layers }).find((f) => f.properties.id || f.properties.tip);
  };
  function events(map) {
    map.on("mousemove", (ev) => {
      const f = hits(map, ev.point);
      map.getCanvas().style.cursor = f?.properties.id ? "pointer" : onPoint ? "crosshair" : "";
      if (f?.properties.tip) tip.show(ev.originalEvent, f.properties.tip);
      else tip.hide();
    });
    map.on("click", (ev) => {
      map.scrollZoom.enable();
      const f = hits(map, ev.point, 6);
      if (f?.properties.id) { tip.hide(); onFeature?.(String(f.properties.id)); return; }
      if (f?.properties.tip) { tip.show(ev.originalEvent, f.properties.tip); return; }   // a tap shows what a hover would
      tip.hide();
      onPoint?.(ev.lngLat.lat, ev.lngLat.lng);
    });
    map.on("movestart", () => tip.hide());
    map.on("styleimagemissing", ({ id }) => {
      if (map.hasImage(id)) return;
      if (id.startsWith("st-")) map.addImage(id, statusImage(id.slice(3)), { pixelRatio: 2 });
      else if (id.startsWith("pin|")) map.addImage(id, pinImage(id), { pixelRatio: 2 });
    });
    host.addEventListener("mouseleave", () => { map.scrollZoom.disable(); tip.hide(); });
  }

  const style = () => basemapStyle(palette(), S.base);
  async function build() {
    try {
      S.base = await maplibre();
    } catch (error) {
      console.warn("minimap:", error);
      onError?.(error);
      return;
    }
    if (S.dead) return;
    try {
      const map = new window.maplibregl.Map({
        container: host, style: style(), bounds: regionBounds(region), attributionControl: false, dragRotate: false, pitchWithRotate: false,
        touchPitch: false, maxZoom: 17, minZoom: 4, renderWorldCopies: false, fadeDuration: 0, scrollZoom: false, dragPan: !touch,
        locale: { "Map.Title": tr("Map") },
      });
      map.touchZoomRotate.disableRotation();
      S.map = map;
      events(map);
      await new Promise((ok) => map.once("style.load", ok));
      if (S.dead) return;
      const text = S.base === "vector" ? "© OpenStreetMap · Protomaps" : "© OpenStreetMap";
      credit.innerHTML = `<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">${esc(text)}</a>`;
      await drawAll();
      settle();
    } catch (error) {
      // the library loaded but the map could not be built (no WebGL context, a bad style): say so
      console.warn("minimap:", error);
      onError?.(error);
    }
  }
  const ready = build();

  const handle = {
    ready,
    /** Replace the features of a group (created above the others the first time). */
    set(name, features) {
      S.groups.set(name, features || []);
      if (S.live) drawGroup(name);
    },
    /** An image under the groups: "coverage" (report.coverage.grid) or "terrain" (planner.terrain); null removes it. */
    image(kind, data) {
      S.images.set(kind, data || null);
      return S.live ? drawImage(kind) : Promise.resolve();
    },
    /** Frame these [lat, lon] points (one: centred at zoom 12), or the region when none. */
    fit(points, { maxZoom = 13 } = {}) {
      const animate = !motion.matches;
      if (!points || !points.length) S.camera = frameRegion(true);
      else if (points.length === 1) S.camera = (map) => map.jumpTo({ center: [points[0][1], points[0][0]], zoom: 12 });
      else {
        const la = points.map((p) => p[0]), lo = points.map((p) => p[1]);
        const bounds = [[Math.min(...lo), Math.min(...la)], [Math.max(...lo), Math.max(...la)]];
        S.camera = (map) => map.fitBounds(bounds, { padding: 24, maxZoom, animate });
      }
      settle();
    },
    /** Move to a point, zooming in to at least `minZoom`. */
    center(lat, lon, minZoom) {
      const map = S.map;
      if (!map) return;
      map.easeTo({ center: [lon, lat], zoom: minZoom === undefined ? map.getZoom() : Math.max(map.getZoom(), minZoom), duration: motion.matches ? 0 : 400 });
    },
    /** Redraw in the current theme's inks; the camera stays. */
    async setTheme() {
      const map = S.map;
      if (!map) return;
      S.live = false;
      map.setStyle(style(), { diff: false });
      await new Promise((ok) => map.once("style.load", ok));
      if (S.dead) return;
      await drawAll();
    },
    destroy() {
      S.dead = true;
      S.live = false;
      watch?.disconnect();
      clearTimeout(hintTimer);
      document.removeEventListener("keydown", onKey);
      S.map?.remove();
      S.map = null;
      tip.remove();
      for (const el of [host, credit, bar, hint]) el?.remove();
    },
  };
  return handle;
}
