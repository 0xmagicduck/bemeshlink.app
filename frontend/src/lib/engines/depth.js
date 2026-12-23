// The atlas in 3D: the measured ground of Belgium raised under the map (MapLibre terrain), a column per
// repeater as tall as its traffic with its state on top, and the busiest links as arcs along which packets
// run. Two custom WebGL2 layers, three draw calls; the movement is computed in the shaders from the clock.
import { cssv } from "./shared";
import { STATUSES, statusOf } from "../status";

// ---------------------------------------------------------------- the ground
// the "ground" of <html data-map-assets> (render.py: MAP_ASSETS), written by scripts/build_ground.py: metres per 250 m cell, rows south to north
const GROUND = { cols: 1118, rows: 935, lat: 49.4511242, lon: 2.5017673, dlat: 0.0022483025315886505, dlon: 0.0035346321567288645 };
let ground = null;
/** The elevations, once (a failed download is tried again at the next call); null where they cannot be had: the map tilts flat. */
export const loadGround = () => (ground ||= fetch(JSON.parse(document.documentElement.dataset.mapAssets || "{}").ground).then(async (r) => {
  if (!r.ok) throw new Error(`ground: ${r.status}`);
  const raw = new Uint8Array(await new Response(r.body.pipeThrough(new DecompressionStream("deflate"))).arrayBuffer());
  const { cols, rows } = GROUND, n = cols * rows, z = new Int16Array(n);
  for (let k = 0; k < n; k++) z[k] = (raw[k] | (raw[n + k] << 8)) + (k >= cols ? z[k - cols] : 0);
  return z;
}).catch((error) => { console.warn("atlas:", error); ground = null; return null; }));

/** Metres above the sea at a point, 0 outside the grid. */
export function heightAt(z, lat, lon) {
  if (!z) return 0;
  const { cols, rows } = GROUND, j = (lat - GROUND.lat) / GROUND.dlat, i = (lon - GROUND.lon) / GROUND.dlon;
  if (!(j >= 0 && i >= 0 && j < rows - 1 && i < cols - 1)) return 0;
  const a = Math.floor(j), b = Math.floor(i), v = j - a, u = i - b, k = a * cols + b;
  return (z[k] * (1 - u) + z[k + 1] * u) * (1 - v) + (z[k + cols] * (1 - u) + z[k + cols + 1] * u) * v;
}

const RAD = Math.PI / 180;
const mercator = (lon, lat) => [(lon + 180) / 360, (1 - Math.asinh(Math.tan(lat * RAD)) / Math.PI) / 2];

/** ground://<times>/<z>/<x>/<y>: the elevations as a terrarium tile, `times` as high (the shading of a country needs steeper hills). */
export async function groundTile({ url }) {
  const [times, tz, tx, ty] = url.slice("ground://".length).split("/").map(Number), z = await loadGround();
  const n = 256, span = 2 ** tz, img = new ImageData(n, n);
  for (let y = 0; y < n; y++) {
    const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (ty + (y + 0.5) / n) / span))) / RAD;
    for (let x = 0; x < n; x++) {
      const v = heightAt(z, lat, ((tx + (x + 0.5) / n) / span) * 360 - 180) * times + 32768, k = 4 * (y * n + x);
      img.data[k] = v >> 8; img.data[k + 1] = v & 255; img.data[k + 2] = (v % 1) * 256; img.data[k + 3] = 255;
    }
  }
  return { data: await createImageBitmap(img, { premultiplyAlpha: "none", colorSpaceConversion: "none" }) };
}

/** Belgium is 280 km wide and 694 m high: seen whole its hills are drawn 16 times higher, 2 times at the scale of a town. */
export const exaggeration = (zoom) => Math.max(2, 16 * 2 ** (0.75 * (7 - zoom)));

// ---------------------------------------------------------------- columns, heads, arcs (WebGL2)
/** Pixels of a column: the square root of the relays of the last 24 hours, from a stub to `TALL` for the busiest. */
const STUB = 5, TALL = 84;
export const columnHeight = (relays, busiest) => STUB + (TALL - STUB) * Math.sqrt(Math.max(0, relays || 0) / Math.max(1, busiest));

const ORIGIN = mercator(4.47, 50.5);   // positions are sent from here: 32 bits hold a metre, not a place on Earth
const SIDES = 6, SEGMENTS = 28;
const rgb = (colour) => { const c = document.createElement("canvas").getContext("2d", { willReadFrequently: true }); c.fillStyle = colour; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v / 255); };

const COMMON = `precision highp float; uniform mat4 u_matrix; uniform float u_px; uniform float u_metre; uniform float u_lift;`;
const PRISM = [`${COMMON} attribute vec3 a_at; attribute vec2 a_spot; attribute vec2 a_size; attribute vec3 a_ink; uniform float u_wide; varying vec3 v_ink;
  void main() { float top = a_at.z; vec2 side = a_at.xy;
    v_ink = a_ink * (top > 1.5 ? 1.0 : 0.62 + 0.2 * dot(normalize(side + 1e-5), vec2(-0.7, 0.7)));
    float z = a_size.x * u_metre + (top > 0.5 ? a_size.y * u_px * u_lift : -4.0 * u_px);
    gl_Position = u_matrix * vec4(a_spot + side * u_wide * u_px, z, 1.0); }`,
`precision mediump float; varying vec3 v_ink; void main() { gl_FragColor = vec4(v_ink, 1.0); }`];
const HEAD = [`${COMMON} attribute vec2 a_spot; attribute vec2 a_size; attribute float a_state; uniform float u_dot; varying float v_state;
  void main() { v_state = a_state; gl_Position = u_matrix * vec4(a_spot, a_size.x * u_metre + (a_size.y * u_lift + 5.0) * u_px, 1.0); gl_PointSize = a_state < 0.0 ? 0.0 : u_dot; }`,
`precision mediump float; uniform sampler2D u_glyphs; uniform float u_states; varying float v_state;
  void main() { vec4 c = texture2D(u_glyphs, vec2((v_state + gl_PointCoord.x) / u_states, gl_PointCoord.y)); if (c.a < 0.35) discard; gl_FragColor = c; }`];
const ARC = [`${COMMON} attribute vec2 a_t; attribute vec4 a_ends; attribute vec4 a_bow; uniform vec2 u_view; uniform float u_width; varying float v_t; varying float v_wave; varying float v_power; varying float v_edge;
  vec4 at(float t) { float lift = 4.0 * t * (1.0 - t) * a_bow.z * u_lift; return u_matrix * vec4(mix(a_ends.xy, a_ends.zw, t), mix(a_bow.x, a_bow.y, t) * u_metre + lift + 2.0 * u_px, 1.0); }
  void main() { vec4 p = at(a_t.x), q = at(a_t.x + (a_t.x > 0.5 ? -0.02 : 0.02)); vec2 d = (q.xy / q.w - p.xy / p.w) * u_view * (a_t.x > 0.5 ? -1.0 : 1.0); d = normalize(d + 1e-6);
    p.xy += vec2(-d.y, d.x) * a_t.y * (u_width + 0.9 * a_bow.w) / u_view * p.w; gl_Position = p; v_t = a_t.x; v_edge = a_t.y; v_power = a_bow.w; v_wave = fract(a_ends.x * 91357.0 + a_ends.w * 53791.0); }`,
`precision highp float; uniform vec3 u_ink; uniform vec3 u_spark; uniform float u_time; uniform float u_lift; varying float v_t; varying float v_wave; varying float v_power; varying float v_edge;
  void main() { float way = v_wave > 0.5 ? v_t : 1.0 - v_t, head = fract(u_time * (0.1 + 0.16 * v_power) + v_wave * 7.0) * 1.5 - 0.25, behind = head - way;
    float spark = u_time < 0.0 ? 0.0 : step(0.0, behind) * smoothstep(0.16, 0.0, behind);
    float a = (0.2 + 0.4 * v_power) * u_lift * smoothstep(1.0, 0.45, abs(v_edge)); a = max(a, spark * u_lift * smoothstep(1.0, 0.6, abs(v_edge)));
    gl_FragColor = vec4(mix(u_ink, u_spark, spark) * a, a); }`];

// a column: SIDES faces and a lid; z is 0 at the foot, 1 at the rim, 2 on the lid
function prism() {
  const out = [], p = (k, z) => [Math.cos((k / SIDES) * 2 * Math.PI), Math.sin((k / SIDES) * 2 * Math.PI), z];
  for (let k = 0; k < SIDES; k++) out.push(p(k, 0), p(k + 1, 0), p(k + 1, 1), p(k, 0), p(k + 1, 1), p(k, 1), [0, 0, 2], p(k, 2), p(k + 1, 2));
  return new Float32Array(out.flat());
}
const strip = () => new Float32Array(Array.from({ length: SEGMENTS + 1 }, (_, i) => [i / SEGMENTS, 1, i / SEGMENTS, -1]).flat());

/**
 * The layer over the raised ground. opts: lift() (0 flat to 1 raised), rise() (the exaggeration in use), time() (seconds, negative when still),
 * size() (1 on a large map, less on a small one),
 * glyph(status) (its symbol as an image).
 */
export function depthLayer({ lift, rise, time, size, glyph }) {
  let gl, map, programs, buffers, glyphs, matrix = null, columns = [], arcs = [], stale = true, inks = null;
  function compile([vs, fs]) {
    const program = gl.createProgram(), uniforms = {}, attributes = {};
    for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(type); gl.shaderSource(s, source); gl.compileShader(s); gl.attachShader(program, s); }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) console.warn("atlas 3D:", gl.getProgramInfoLog(program), ...gl.getAttachedShaders(program).map((s) => gl.getShaderInfoLog(s)));
    for (let i = gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i--;) { const { name } = gl.getActiveUniform(program, i); uniforms[name] = gl.getUniformLocation(program, name); }
    for (let i = gl.getProgramParameter(program, gl.ACTIVE_ATTRIBUTES); i--;) { const { name } = gl.getActiveAttrib(program, i); attributes[name] = gl.getAttribLocation(program, name); }
    return { program, uniforms, attributes };
  }
  // the attributes of one buffer, [name, size]…, once per instance or per vertex
  function bind({ attributes }, buffer, fields, divisor) {
    const stride = 4 * fields.reduce((sum, [, size]) => sum + size, 0);
    let offset = 0;
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    for (const [name, size] of fields) {
      const at = attributes[name];
      if (at !== undefined) { gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, size, gl.FLOAT, false, stride, offset); gl.vertexAttribDivisor(at, divisor); }
      offset += 4 * size;
    }
  }
  const release = ({ attributes }) => { for (const at of Object.values(attributes)) { gl.vertexAttribDivisor(at, 0); gl.disableVertexAttribArray(at); } };
  function upload() {
    const spot = (lon, lat) => { const [x, y] = mercator(lon, lat); return [x - ORIGIN[0], y - ORIGIN[1]]; };
    const head = (c) => (c.head ? STATUSES.indexOf(c.status) : -1);
    const send = (buffer, rows) => { gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(rows.flat()), gl.STATIC_DRAW); };
    send(buffers.columns, columns.map((c) => [...spot(c.lon, c.lat), c.ground, c.height, ...inks.states[c.status], head(c)]));
    send(buffers.arcs, arcs.map((a) => { const p = spot(a.from.lon, a.from.lat), q = spot(a.to.lon, a.to.lat); return [...p, ...q, a.from.ground, a.to.ground, 0.32 * Math.hypot(q[0] - p[0], q[1] - p[1]), a.power]; }));
    stale = false;
  }
  function ink() {
    inks = { arc: rgb(cssv("--green")), spark: rgb(cssv("--ink")), states: Object.fromEntries(STATUSES.map((s) => [s, rgb(cssv(statusOf(s).color))])) };
    const size = 64, cv = document.createElement("canvas"), x = cv.getContext("2d");
    cv.width = size * STATUSES.length; cv.height = size;
    STATUSES.forEach((s, i) => x.drawImage(glyph(s), i * size, 0, size, size));
    gl.bindTexture(gl.TEXTURE_2D, glyphs);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, cv);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  }
  const px = () => size() / (512 * 2 ** map.getZoom());            // a pixel at the middle of the map, in mercator units
  const metre = () => rise() / (40075016.7 * Math.cos(map.getCenter().lat * RAD));   // a metre of ground as it is drawn
  return {
    id: "depth", type: "custom", renderingMode: "3d",
    /** columns: [{pk, lon, lat, ground (m), height (px), status, head: its symbol stands on top}]; arcs: [{from, to: {lon, lat, ground}, power 0..1}] */
    set(nextColumns, nextArcs) { columns = nextColumns; arcs = nextArcs; stale = true; map?.triggerRepaint(); },
    onAdd(m, context) {
      map = m; gl = context;
      programs = [PRISM, HEAD, ARC].map(compile);
      buffers = { prism: gl.createBuffer(), strip: gl.createBuffer(), columns: gl.createBuffer(), arcs: gl.createBuffer() };
      gl.bindBuffer(gl.ARRAY_BUFFER, buffers.prism); gl.bufferData(gl.ARRAY_BUFFER, prism(), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffers.strip); gl.bufferData(gl.ARRAY_BUFFER, strip(), gl.STATIC_DRAW);
      glyphs = gl.createTexture();
      ink();
      stale = true;
    },
    onRemove() { for (const b of Object.values(buffers)) gl.deleteBuffer(b); for (const p of programs) gl.deleteProgram(p.program); gl.deleteTexture(glyphs); map = null; },
    render(_, args) {
      const up = lift();
      if (up <= 0) return;
      if (stale) upload();
      const m = Array.from(args.defaultProjectionData?.mainMatrix || args.modelViewProjectionMatrix);
      for (let i = 0; i < 4; i++) m[12 + i] += m[i] * ORIGIN[0] + m[4 + i] * ORIGIN[1];
      matrix = m;
      const canvas = gl.canvas, dpr = canvas.width / canvas.clientWidth, close = Math.min(1, Math.max(0, (map.getZoom() - 6) / 5));
      const [prisms, heads, bows] = programs, spot = [["a_spot", 2], ["a_size", 2], ["a_ink", 3], ["a_state", 1]];
      const use = (p) => {
        gl.useProgram(p.program);
        gl.uniformMatrix4fv(p.uniforms.u_matrix, false, new Float32Array(m));
        gl.uniform1f(p.uniforms.u_px, px()); gl.uniform1f(p.uniforms.u_metre, metre()); gl.uniform1f(p.uniforms.u_lift, up);
      };
      gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.depthMask(true);
      gl.disable(gl.CULL_FACE); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      use(prisms);
      gl.uniform1f(prisms.uniforms.u_wide, 1.5 + 2.6 * close);
      bind(prisms, buffers.prism, [["a_at", 3]], 0); bind(prisms, buffers.columns, spot, 1);
      gl.drawArraysInstanced(gl.TRIANGLES, 0, SIDES * 9, columns.length);
      release(prisms);
      gl.depthMask(false);
      use(bows);
      gl.uniform2f(bows.uniforms.u_view, canvas.width / 2, canvas.height / 2); gl.uniform1f(bows.uniforms.u_width, (0.8 + 0.5 * close) * dpr);
      gl.uniform1f(bows.uniforms.u_time, time()); gl.uniform3f(bows.uniforms.u_ink, ...inks.arc); gl.uniform3f(bows.uniforms.u_spark, ...inks.spark);
      bind(bows, buffers.strip, [["a_t", 2]], 0); bind(bows, buffers.arcs, [["a_ends", 4], ["a_bow", 4]], 1);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 2 * (SEGMENTS + 1), arcs.length);
      release(bows);
      use(heads);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, glyphs);
      gl.uniform1i(heads.uniforms.u_glyphs, 0); gl.uniform1f(heads.uniforms.u_states, STATUSES.length); gl.uniform1f(heads.uniforms.u_dot, (10 + 6 * close) * dpr * (0.4 + 0.6 * size()));
      bind(heads, buffers.columns, spot, 0);
      gl.drawArrays(gl.POINTS, 0, columns.length);
      release(heads);
    },
    /** The repeater whose column passes within `reach` pixels of a point of the canvas, the nearest to the eye first; null when none does. */
    pick(point, reach = 7) {
      if (!map || !matrix || lift() < 1) return null;
      const { clientWidth: w, clientHeight: h } = gl.canvas, unit = px(), m = metre();
      const project = (x, y, z) => { const at = (i) => matrix[i] * x + matrix[4 + i] * y + matrix[8 + i] * z + matrix[12 + i], k = at(3); return [(at(0) / k + 1) * w / 2, (1 - at(1) / k) * h / 2, k]; };
      let best = null;
      for (const c of columns) {
        const [mx, my] = mercator(c.lon, c.lat), x = mx - ORIGIN[0], y = my - ORIGIN[1];
        const [ax, ay] = project(x, y, c.ground * m), [bx, by, far] = project(x, y, c.ground * m + (c.height + (c.head ? 5 : 0)) * unit);
        const t = Math.min(1, Math.max(0, ((point.x - ax) * (bx - ax) + (point.y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2 || 1)));
        if (Math.hypot(point.x - ax - t * (bx - ax), point.y - ay - t * (by - ay)) <= reach && (!best || far < best.far)) best = { pk: c.pk, far };
      }
      return best?.pk ?? null;
    },
  };
}
