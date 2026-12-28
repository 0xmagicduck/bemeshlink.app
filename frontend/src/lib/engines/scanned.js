// A repeater as its owner scanned it: a small textured model that takes the place of the usual equipment on top of its mast
// (depth.js), and that a page shows alone (viewer). The server makes the file (its encoder gives the format) and lists the ones to show.
import { COMMON, PLACE, addressOf, inflated, tools } from "./gl.js";

const HEAD = 36, MOST_FACES = 20000;
/** The model of one repeater, as meshinsight/scanprep.py writes it (encode); throws on anything else. No scale is known: x and y from its mast, z up from its foot, v is 0 on the top row of the picture. */
export function readScan(raw) {
  const at = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  if (raw.length < HEAD || String.fromCharCode(...raw.subarray(0, 6)) !== "BMLOWN" || at.getUint16(6, true) !== 1) throw new Error("scan: not a model");
  const points = at.getUint16(8, true), faces = at.getUint16(10, true), [half, height, wide, ...tip] = [12, 16, 20, 24, 28].map((k) => at.getFloat32(k, true)), skin = at.getUint32(32, true), from = HEAD + 16 * points, end = from + 6 * faces;
  if (!faces || faces > MOST_FACES || raw.length !== end + skin || ![half, height, wide].every((v) => v > 0 && v < 100) || !tip.every((v) => Math.abs(v) <= wide)) throw new Error("scan: a broken model");
  const order = new Uint16Array(raw.slice(from, end).buffer);
  if (order.some((k) => k >= points) || raw[end] !== 0xff || raw[end + 1] !== 0xd8) throw new Error("scan: a broken model");
  return { vertices: raw.slice(HEAD, from), order, half, height, wide, tip, skin: raw.slice(end) };
}

// u_fit: metres of the model for the cube of its positions, and how high above the ground it begins. The picture holds the light of the
// day it was taken in: v_gain brings a dark day and a white sky to the same middle (its smallest copy is its average colour), then
// the shape is only underlined, and what would burn bends before white. The copy used is one size larger than it should be: neighbours
// of the picture that are far apart on the repeater mix less.
export const SCANNED = [`#version 300 es
  ${COMMON} ${PLACE} in vec4 a_at; in vec4 a_normal; in vec2 a_uv; in vec2 a_spot; in vec2 a_size; uniform float u_rig; uniform vec2 u_fit; uniform float u_half; uniform sampler2D u_skin; out vec3 v_normal; out vec2 v_uv; flat out float v_gain;
  void main() { vec3 p = (a_at.xyz / 32767.0 * u_half * u_fit.x + vec3(0.0, 0.0, u_fit.y)) * u_rig; v_normal = a_normal.xyz; v_uv = a_uv / 65535.0;
    v_gain = clamp(0.22 / max(dot(textureLod(u_skin, vec2(0.5), 99.0).rgb, vec3(0.21, 0.72, 0.07)), 0.01), 0.8, 2.0);
    gl_Position = place(vec3(a_spot + vec2(p.x, -p.y) * u_px, a_size.x * u_metre + (p.z + a_size.y * u_lift) * u_px)); }`,
`#version 300 es
  precision highp float; in vec3 v_normal; in vec2 v_uv; flat in float v_gain; uniform sampler2D u_skin; uniform vec3 u_sun; uniform float u_dark; out vec4 colour;
  void main() { vec3 n = normalize(v_normal), sky = mix(vec3(0.74, 0.73, 0.72), vec3(0.93, 0.95, 1.0), n.z * 0.5 + 0.5) * mix(1.0, 0.36, u_dark), sun = vec3(0.38, 0.36, 0.32) * mix(1.0, 0.6, u_dark) * max(dot(n, u_sun), 0.0);
    vec3 c = texture(u_skin, v_uv, -1.0).rgb * v_gain * (sky + sun); c = min(c, 0.6) + 0.4 * (1.0 - exp(-max(c - 0.6, 0.0) / 0.4));
    colour = vec4(pow(c, vec3(0.4545)), 1.0); }`];

/** The model on the graphics chip. */
export function mount(gl, { vertices, order, half, height, wide, tip }, picture) {
  const points = gl.createBuffer(), faces = gl.createBuffer(), skin = gl.createTexture();
  gl.bindBuffer(gl.ARRAY_BUFFER, points); gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, faces); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, order, gl.STATIC_DRAW);
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, skin);
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.SRGB8_ALPHA8, gl.RGBA, gl.UNSIGNED_BYTE, picture); gl.generateMipmap(gl.TEXTURE_2D);
  for (const [key, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, v);
  picture.close?.();
  const scale = Math.min(TALL / height, WIDE / wide);
  return {
    height, wide: wide * scale, tip: tip.map((v) => v * scale),
    /** Its scale on a mast whose antenna ends `top` metres up, and where it begins: every repeater ends at the same height, which its traffic alone changes. */
    fit: (top) => [scale, top - height * scale],
    draw(program, bind) {
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, skin); gl.uniform1i(program.uniforms.u_skin, 0); gl.uniform1f(program.uniforms.u_half, half);
      bind(program, points, [["a_at", 4, gl.SHORT, 8], ["a_normal", 4, gl.BYTE, 4], ["a_uv", 2, gl.UNSIGNED_SHORT, 4]], 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, faces); gl.drawElementsInstanced(gl.TRIANGLES, order.length, gl.UNSIGNED_SHORT, 0, 1);
    },
    free() { gl.deleteBuffer(points); gl.deleteBuffer(faces); gl.deleteTexture(skin); },
  };
}
/** The room it has on a mast, in metres of the usual model: as high as all that one carries, as wide as its shadow. */
const TALL = 1.55, WIDE = 0.5;
const picture = (skin, side) => createImageBitmap(new Blob([skin], { type: "image/jpeg" }), { premultiplyAlpha: "none", colorSpaceConversion: "none", ...(side && { resizeWidth: side, resizeHeight: side, resizeQuality: "high" }) });

/** The scans of a map: asked for when their repeater stands on screen, the nearest first, `MOST` of them kept on the graphics chip. */
const MOST = 16, AT_ONCE = 2, SIDE = 512;      // 1.4 MB each with its smaller copies, 512 pixels for the 90 it is drawn with
export function shelf(gl, compile, repaint) {
  let list = {}, frame = 0, wanted = [], busy = 0, over = false, program = null;
  const held = new Map();       // key → {url, used, ready: [model, picture], shown, failed}
  const drop = (pk) => { const s = held.get(pk); s.shown?.free(); s.ready?.[1].close?.(); held.delete(pk); };
  const fetchOne = (pk, url) => {
    const s = { url, used: frame };
    held.set(pk, s); busy++;
    inflated(url).then(readScan).then(async (model) => { const drawn = await picture(model.skin, SIDE); if (over || held.get(pk) !== s) drawn.close(); else s.ready = [model, drawn]; })
      .catch((error) => { s.failed = true; console.warn("atlas:", error); }).finally(() => { busy--; if (!over) repaint(); });
  };
  const empty = () => { over = true; list = {}; for (const pk of [...held.keys()]) drop(pk); if (program) gl.deleteProgram(program.program); program = null; };
  return {
    get program() { return program; },
    /** Which repeaters have one: asked again at each approach, so that one taken down is not drawn for long. */
    ask() {
      const url = addressOf("models");
      if (url) fetch(url).then((r) => (r.ok ? r.json() : null)).then((got) => {
        if (over || !got?.models) return;
        list = got.models;
        for (const [pk, s] of held) if (list[pk] !== s.url || s.failed) drop(pk);
        repaint();
      }).catch(() => {});      // no server, or none within reach: the usual equipment
    },
    get(pk, far) {
      const s = held.get(pk);
      if (s) s.used = frame;
      if (s?.shown) return s.shown;
      if (Object.hasOwn(list, pk) && !s) wanted.push([far, pk]);
      return null;
    },
    /** Once a frame, after the repeaters: one that has arrived goes to the graphics chip, the next ones are asked for. */
    load() {
      const arrived = [...held.values()].find((s) => s.ready);
      if (arrived && !gl.isContextLost()) {
        program ||= compile(SCANNED);
        if (!program.linked) { empty(); return; }      // a graphics chip that refuses it keeps the usual equipment
        arrived.shown = mount(gl, ...arrived.ready); arrived.ready = null; repaint();
      }
      wanted.sort((a, b) => a[0] - b[0]);
      for (const [, pk] of wanted) {
        if (busy >= AT_ONCE) break;
        if (held.size >= MOST) { const [old] = [...held].filter(([, s]) => s.used < frame).sort((a, b) => a[1].used - b[1].used); if (!old) break; drop(old[0]); }
        fetchOne(pk, list[pk]);
      }
      wanted = []; frame++;
    },
    wide: (pk) => held.get(pk)?.shown?.wide,
    empty,
  };
}

/** The side of its mast that carries most of it, as the angle to look from: its front, as far as a scan can tell. */
export function front({ vertices, order }) {
  const at = new Int16Array(vertices.buffer), sum = [0, 0];
  for (let i = 0; i < order.length; i += 3) {
    const [a, b, c] = [0, 1, 2].map((k) => at.subarray(8 * order[i + k], 8 * order[i + k] + 3)), [u, v] = [b, c].map((q) => [0, 1, 2].map((k) => q[k] - a[k]));
    const area = Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]);
    for (const k of [0, 1]) sum[k] += area * (a[k] + b[k] + c[k]);
  }
  return Math.atan2(sum[0], -sum[1]);
}

/** How long the first turn of a model alone takes, in ms; half its angle of view, and the closest it is seen from. */
const TURN = 5000, VIEW = 0.35, CLOSEST = 0.35;
/**
 * One model alone in a canvas, on what the page paints under it: turned with a finger, the mouse or the arrows, nearer with two fingers, + and -.
 * Resolves to { zoom(times), stop() }: the page's own buttons call the first (1.25 is larger, 0.8 smaller). A canvas serves once: after
 * stop() another model needs another one, since the browser gives few of these contexts and this one is handed back at once.
 */
export async function viewer(canvas, url) {
  const model = readScan(await inflated(url)), gl = canvas.getContext("webgl2", { antialias: true, alpha: true });
  if (!gl) throw new Error("no WebGL 2");
  const { compile, bind, release } = tools(gl), quit = new AbortController(), over = quit.signal, watchers = [];
  const stop = () => { quit.abort(); for (const w of watchers) w.disconnect(); cancelAnimationFrame(queued); gl.getExtension("WEBGL_lose_context")?.loseContext(); };
  let program, worn, queued = 0, turn = front(model) + 0.5, lean = 0.25, near = 1;
  async function dress() {
    const skin = await picture(model.skin);
    if (over.aborted) { skin.close(); return; }
    program = compile(SCANNED); worn = mount(gl, model, skin);
    if (!program.linked && !gl.isContextLost()) throw new Error("no shader");
    again();
  }
  // at first sight it goes once around, from its front to its front, which shows that it turns: not for a reader who asked for less movement
  let rest = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 2 * Math.PI, seen = false, began = 0;
  // what is looked at: the middle, and closer the part where most of the model is, not the bare half of an antenna
  const heights = new Int16Array(model.vertices.buffer).filter((_, k) => k % 8 === 2), heart = heights.reduce((sum, z) => sum + z, 0) / heights.length / 32767 * model.half;
  function draw(now) {
    queued = 0;
    const dots = Math.min(2, devicePixelRatio), w = Math.round(canvas.clientWidth * dots), h = Math.round(canvas.clientHeight * dots);
    if (!worn || !w || !h) return;       // not here, or not shown: it is asked again when it is
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    if (rest && seen) { began ||= now; rest = Math.PI * (1 + Math.cos(Math.PI * Math.min(1, (now - began) / TURN))); again(); }
    // the camera turns around the model, whole in the canvas whatever its shape: columns of view, then perspective
    const tan = Math.tan(VIEW), whole = Math.max(Math.hypot(model.height / 2, model.wide) / tan, model.wide / (tan * w / h)) + model.wide, d = whole * near;
    const at = turn - rest, [cs, sn, cl, sl] = [Math.cos(at), Math.sin(at), Math.cos(lean), Math.sin(lean)], eye = [sn * cl, -cs * cl, sl], right = [cs, sn, 0], upward = [-sn * sl, cs * sl, cl];
    const mid = model.height / 2 + (heart - model.height / 2) * Math.max(0, 1 - near) / (1 - CLOSEST), z0 = d / 20, z1 = d * 4, a = (z1 + z0) / (z0 - z1), b = 2 * z1 * z0 / (z0 - z1);
    const row = (v, k, t) => [v[0] * k, -v[1] * k, v[2] * k, t * k], x = row(right, h / w / tan, 0), y = row(upward, 1 / tan, -mid * cl), depth = [eye[0], -eye[1], eye[2], -mid * sl - d];
    const m = new Float32Array(16);
    for (let i = 0; i < 4; i++) { m[4 * i] = x[i]; m[4 * i + 1] = y[i]; m[4 * i + 2] = a * depth[i] + (i === 3 ? b : 0); m[4 * i + 3] = -depth[i]; }
    gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST);
    gl.useProgram(program.program);
    gl.uniformMatrix4fv(program.uniforms.u_matrix, false, m);
    for (const [name, v] of [["u_px", 1], ["u_metre", 0], ["u_lift", 0], ["u_rig", 1], ["u_dark", 0]]) gl.uniform1f(program.uniforms[name], v);
    gl.uniform2f(program.uniforms.u_fit, 1, 0); gl.uniform3f(program.uniforms.u_eye, 0, 0, 0); gl.uniform3f(program.uniforms.u_sun, ...[sn * 0.6 - cs * 0.5, -cs * 0.6 - sn * 0.5, 0.62]);
    worn.draw(program, bind); release(program);
  }
  function again() { if (!over.aborted) queued ||= requestAnimationFrame(draw); }
  const move = (dx, dy, closer = 1) => {
    turn += dx - rest; rest = 0;       // a hand on it ends the first turn where it is
    lean = Math.min(1.5, Math.max(-0.6, lean + dy)); near = Math.min(1.5, Math.max(CLOSEST, near * closer)); again();
  };
  const on = (what, act, options) => canvas.addEventListener(what, act, { ...options, signal: over });
  // one finger turns it sideways and, once it does, leans it too; upwards it scrolls the page, which a canvas as wide as a phone would else trap
  canvas.style.touchAction = "pan-y";
  const fingers = new Map(), spread = () => { const [a, b] = fingers.values(); return b ? Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)) : 1; };
  on("touchstart", (e) => { if (e.touches.length > 1 && e.cancelable) e.preventDefault(); }, { passive: false });      // two fingers are for the model
  on("pointerdown", (e) => { if (e.button) return; canvas.setPointerCapture(e.pointerId); fingers.set(e.pointerId, { x: e.clientX, y: e.clientY }); });
  on("pointermove", (e) => {
    const was = fingers.get(e.pointerId), before = spread();
    if (!was) return;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    move((was.x - e.clientX) / 120 / fingers.size, (e.clientY - was.y) / 160 / fingers.size, before / spread());
  });
  for (const end of ["pointerup", "pointercancel"]) on(end, (e) => fingers.delete(e.pointerId));
  on("wheel", (e) => { if (e.ctrlKey) { e.preventDefault(); move(0, 0, 2 ** (e.deltaY / 200)); } }, { passive: false });      // a pinch on a trackpad; the wheel alone scrolls the page
  on("keydown", (e) => {      // the arrows say where the eye goes
    const step = { ArrowLeft: [-0.2, 0], ArrowRight: [0.2, 0], ArrowUp: [0, 0.12], ArrowDown: [0, -0.12], "+": [0, 0, 0.8], "=": [0, 0, 0.8], "-": [0, 0, 1.25] }[e.key];
    if (step && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); move(...step); }
  });
  on("webglcontextlost", (e) => e.preventDefault());      // a phone takes it back from a page left behind, and gives another one
  on("webglcontextrestored", () => dress().catch((error) => console.warn("scan:", error)));
  try { await dress(); } catch (error) { stop(); throw error; }
  watchers.push(new ResizeObserver(again), new IntersectionObserver(([{ isIntersecting }]) => { if (isIntersecting && !seen) { seen = true; again(); } }, { threshold: 0.3 }));
  for (const w of watchers) w.observe(canvas);
  return { zoom: (times) => move(0, 0, 1 / times), stop };
}
