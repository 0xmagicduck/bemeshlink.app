/* Private viewer of the street scans: every walk on a map, then its 3D scene (Gaussian splats
   rebuilt from the blurred pictures) to walk through like a street view. Admin token only.
   The splat renderer follows the approach of antimatter15/splat (MIT): per-splat 3D covariance
   packed in a texture, depth sort in a worker, one screen-space ellipse per splat. */
(function () {
  "use strict";
  const API = "/api/v1/scan/admin";
  const ROW = 32;                         // bytes per splat: 3 f32 position, 3 f32 scale, 4 u8 rgba, 4 u8 quaternion

  // ------------------------------------------------------------------ pure helpers (tested under Node)
  function splatCount(buffer) { return Math.floor(buffer.byteLength / ROW); }

  // 3D covariance of one splat, sigma = R S S^T R^T, as its 6 distinct terms
  function covariance(scale, q) {
    let [w, x, y, z] = q;
    const n = Math.hypot(w, x, y, z) || 1;
    w /= n; x /= n; y /= n; z /= n;
    const R = [
      1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y),
      2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x),
      2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y),
    ];
    const M = [];
    for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) M.push(R[r * 3 + c] * scale[c]);
    const s = (i, j) => M[i * 3] * M[j * 3] + M[i * 3 + 1] * M[j * 3 + 1] + M[i * 3 + 2] * M[j * 3 + 2];
    return [s(0, 0), s(0, 1), s(0, 2), s(1, 1), s(1, 2), s(2, 2)];
  }

  // camera-to-world rotation (row-major 3x3, OpenCV axes: x right, y down, z forward) and centre -> view matrix (column-major)
  function viewMatrix(R, t) {
    return [
      R[0], R[1], R[2], 0,
      R[3], R[4], R[5], 0,
      R[6], R[7], R[8], 0,
      -(t[0] * R[0] + t[1] * R[3] + t[2] * R[6]), -(t[0] * R[1] + t[1] * R[4] + t[2] * R[7]),
      -(t[0] * R[2] + t[1] * R[5] + t[2] * R[8]), 1,
    ];
  }
  function projectionMatrix(fx, fy, width, height, near = 0.2, far = 400) {
    return [(2 * fx) / width, 0, 0, 0, 0, -(2 * fy) / height, 0, 0, 0, 0, far / (far - near), 1, 0, 0, -(far * near) / (far - near), 0];
  }
  // rotations applied to a camera-to-world matrix
  function yaw(R, a) {                    // about the world up axis (z, ENU)
    const c = Math.cos(a), s = Math.sin(a);
    return [c * R[0] - s * R[3], c * R[1] - s * R[4], c * R[2] - s * R[5],
      s * R[0] + c * R[3], s * R[1] + c * R[4], s * R[2] + c * R[5], R[6], R[7], R[8]];
  }
  function pitch(R, a) {                  // about the camera's own x axis
    const c = Math.cos(a), s = Math.sin(a);
    return [R[0], c * R[1] + s * R[2], -s * R[1] + c * R[2],
      R[3], c * R[4] + s * R[5], -s * R[4] + c * R[5],
      R[6], c * R[7] + s * R[8], -s * R[7] + c * R[8]];
  }
  // camera-to-world rotation looking along a compass heading (degrees, 0 = north), level
  function headingRotation(deg) {
    const h = (deg * Math.PI) / 180, f = [Math.sin(h), Math.cos(h), 0], r = [Math.cos(h), -Math.sin(h), 0], d = [0, 0, -1];
    return [r[0], d[0], f[0], r[1], d[1], f[1], r[2], d[2], f[2]];
  }
  // depth order (near first) of the splats seen by a view matrix: 16-bit counting sort
  function depthOrder(positions, count, view) {
    const depth = new Int32Array(count), order = new Uint32Array(count);
    let lo = Infinity, hi = -Infinity;
    for (let i = 0; i < count; i++) {
      const d = (view[2] * positions[3 * i] + view[6] * positions[3 * i + 1] + view[10] * positions[3 * i + 2]) * 4096;
      depth[i] = d | 0;
      if (depth[i] < lo) lo = depth[i];
      if (depth[i] > hi) hi = depth[i];
    }
    const scale = (256 * 256 - 1) / Math.max(1, hi - lo), counts = new Uint32Array(256 * 256);
    for (let i = 0; i < count; i++) { depth[i] = ((depth[i] - lo) * scale) | 0; counts[depth[i]]++; }
    const starts = new Uint32Array(256 * 256);
    for (let i = 1; i < 256 * 256; i++) starts[i] = starts[i - 1] + counts[i - 1];
    for (let i = 0; i < count; i++) order[starts[depth[i]]++] = i;
    return order;
  }
  // the capture to go to from `current` when stepping forward/back along the walk
  function stepCapture(cameras, current, dir) {
    const order = cameras.map((c, i) => [c.idx, i]).sort((a, b) => a[0] - b[0]);
    const at = order.findIndex(([, i]) => i === current);
    const next = order[Math.min(order.length - 1, Math.max(0, at + dir))];
    return next ? next[1] : current;
  }

  const api = { splatCount, covariance, viewMatrix, projectionMatrix, yaw, pitch, headingRotation, depthOrder, stepCapture };
  if (typeof module !== "undefined") module.exports = api;
  if (typeof document === "undefined" || !document.getElementById("sv-app")) return;

  // ------------------------------------------------------------------ page
  const $ = (id) => document.getElementById(id);
  const S = { token: sessionStorage.getItem("sv-token") || "", scans: [], map: null, layers: [], scan: null,
    cameras: [], cam: 0, R: null, pos: null, fov: 70, photos: {}, gl: null, keys: new Set(), free: false };

  async function call(path, method = "GET") {
    const r = await fetch(API + path, { method, headers: { Authorization: "Bearer " + S.token }, cache: "no-store" });
    if (r.status === 401) { sessionStorage.removeItem("sv-token"); throw new Error("token"); }
    if (!r.ok) throw new Error(String(r.status));
    return r.json();
  }
  const fmtDate = (s) => new Date(s * 1000).toLocaleString("fr-BE", { dateStyle: "short", timeStyle: "short" });
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function quality(sc) {
    const r = sc.reconstruction || {}, m = r.metrics || {};
    if (!sc.splat) return ["photos seules", "mid"];
    if (r.reliable) return ["3D fiable", "ok"];
    return [m.registered ? `3D partielle (${m.registered}/${m.images} photos placées)` : "3D non fiable", "bad"];
  }

  async function login(ev) {
    if (ev) ev.preventDefault();
    S.token = $("sv-token").value.trim() || S.token;
    try {
      const data = await call("/scans");
      sessionStorage.setItem("sv-token", S.token);
      S.scans = data.scans;
      $("sv-login").hidden = true; $("sv-main").hidden = false;
      listScans();
    } catch (e) {
      $("sv-login-error").textContent = e.message === "token" ? "Jeton refusé." : "Serveur injoignable : " + e.message;
      $("sv-login-error").hidden = false;
    }
  }

  function listScans() {
    if (!S.map) {
      S.map = L.map("sv-map", { zoomControl: true }).setView([50.85, 4.36], 12);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(S.map);
    }
    S.layers.forEach((l) => l.remove()); S.layers = [];
    const box = [];
    $("sv-list").innerHTML = S.scans.length ? "" : "<p>Aucun scan traité pour l’instant.</p>";
    S.scans.forEach((sc) => {
      const [label, cls] = quality(sc);
      const li = document.createElement("li");
      li.innerHTML = `<button><b>${esc(fmtDate(sc.created))}</b> · ${esc(sc.region || "–")}<br>` +
        `<span class="sv-tag ${cls}">${esc(label)}</span> ${sc.photos} photos floutées · ${Math.round(sc.path_m || 0)} m</button>`;
      li.querySelector("button").onclick = () => openScan(sc.id);
      $("sv-list").appendChild(li);
      if (sc.path.length) {
        const line = L.polyline(sc.path, { color: cls === "ok" ? "#1a7f37" : cls === "bad" ? "#c2410c" : "#2563eb", weight: 5 })
          .addTo(S.map).on("click", () => openScan(sc.id));
        S.layers.push(line); box.push(...sc.path);
      }
    });
    if (box.length) S.map.fitBounds(box, { padding: [30, 30] });
  }

  async function openScan(id) {
    $("sv-status").textContent = "Chargement…";
    const sc = await call("/scans/" + id);
    S.scan = sc; S.photos = {}; S.R = null; S.pos = null;
    $("sv-photo").classList.remove("big");
    $("sv-canvas").hidden = false;
    sc.photos.forEach((p) => { S.photos[p.idx] = p; });
    $("sv-main").hidden = true; $("sv-view").hidden = false;
    const r = sc.reconstruction || {}, m = r.metrics || {};
    $("sv-facts").innerHTML = [
      `<b>${esc(fmtDate(sc.created))}</b> · ${esc(sc.region || "–")}`,
      `Reconstruction : ${esc(r.status || "–")}${r.limited_by ? " (limitée : " + esc(r.limited_by) + ")" : ""} · ` +
        (r.reliable ? "<span class='sv-tag ok'>fiable</span>" : "<span class='sv-tag bad'>non fiable</span>"),
      m.images ? `Photos placées ${m.registered}/${m.images} · recalage GPS médian ${m.residual_median_m ?? "–"} m · ` +
        `PSNR hors entraînement ${m.holdout_psnr_db ?? "–"} dB · ${m.gaussians ?? "–"} gaussiennes` : "",
      "Visages et plaques floutés (EgoBlur). Liens valables " + Math.round(sc.expires_s / 60) + " min.",
    ].filter(Boolean).join("<br>");
    S.scene = !!(sc.splat && sc.cameras);
    if (S.scene) {
      $("sv-status").textContent = "Téléchargement de la scène 3D…";
      const [cams, buf] = await Promise.all([fetch(sc.cameras).then((r) => r.json()),
        fetch(sc.splat).then((r) => r.arrayBuffer())]);
      S.cameras = cams.cameras;
      goCapture(0);                       // the first capture's pose, before the first frame
      startGL(buf);
      $("sv-status").textContent = `${splatCount(buf).toLocaleString("fr-BE")} gaussiennes · ← → capture précédente/suivante · ` +
        "glisser pour regarder · ZQSD/WASD pour se déplacer · molette pour zoomer";
    } else {
      S.cameras = sc.photos.map((p) => ({ idx: p.idx }));
      $("sv-canvas").hidden = true;
      goCapture(0);
      $("sv-status").textContent = "Pas de scène 3D pour cette marche : photos floutées seules (← →).";
    }
  }

  function goCapture(i) {
    S.cam = Math.max(0, Math.min(S.cameras.length - 1, i));
    const c = S.cameras[S.cam];
    if (!c) return;
    if (c.rotation) { S.R = c.rotation.flat(); S.pos = c.position.slice(); }
    const p = S.photos[c.idx];
    $("sv-photo").hidden = !p;
    if (p) $("sv-photo-img").src = p.url;
    $("sv-capture").textContent = `Capture ${S.cam + 1}/${S.cameras.length}`;
    $("sv-photo").classList.toggle("big", !S.scene);       // photos only: the picture is the view
  }

  // ------------------------------------------------------------------ WebGL2 splat renderer
  const VERT = `#version 300 es
precision highp float; precision highp int;
uniform highp usampler2D u_tex; uniform mat4 projection, view; uniform vec2 focal, viewport;
in vec2 position; in int index; out vec4 vColor; out vec2 vPosition;
void main() {
  ivec2 at = ivec2((uint(index) & 0x3ffu) << 1, uint(index) >> 10);
  uvec4 cen = texelFetch(u_tex, at, 0);
  vec4 cam = view * vec4(uintBitsToFloat(cen.xyz), 1.0);
  vec4 p = projection * cam;
  float clip = 1.2 * p.w;
  // closer than 30 cm (the scene is in metres): floaters glued to the lens, never real street
  if (cam.z <= 0.3 || p.x < -clip || p.x > clip || p.y < -clip || p.y > clip) { gl_Position = vec4(0, 0, 2, 1); return; }
  uvec4 cov = texelFetch(u_tex, at + ivec2(1, 0), 0);
  vec2 a = unpackHalf2x16(cov.x), b = unpackHalf2x16(cov.y), c = unpackHalf2x16(cov.z);
  mat3 V = mat3(a.x, a.y, b.x, a.y, b.y, c.x, b.x, c.x, c.y);
  mat3 J = mat3(focal.x / cam.z, 0.0, -(focal.x * cam.x) / (cam.z * cam.z),
                0.0, -focal.y / cam.z, (focal.y * cam.y) / (cam.z * cam.z), 0.0, 0.0, 0.0);
  mat3 T = transpose(mat3(view)) * J;
  mat3 c2 = transpose(T) * V * T;
  c2[0][0] += 0.3; c2[1][1] += 0.3;
  float mid = (c2[0][0] + c2[1][1]) / 2.0, rad = length(vec2((c2[0][0] - c2[1][1]) / 2.0, c2[0][1]));
  float l1 = mid + rad, l2 = mid - rad;
  if (l2 <= 0.0) { gl_Position = vec4(0, 0, 2, 1); return; }
  vec2 d = normalize(vec2(c2[0][1], l1 - c2[0][0]));
  vec2 major = min(sqrt(2.0 * l1), 1024.0) * d, minor = min(sqrt(2.0 * l2), 1024.0) * vec2(d.y, -d.x);
  vColor = vec4(cov.w & 0xffu, (cov.w >> 8) & 0xffu, (cov.w >> 16) & 0xffu, (cov.w >> 24) & 0xffu) / 255.0;
  vPosition = position;
  vec2 ctr = p.xy / p.w;
  gl_Position = vec4(ctr + position.x * major / viewport + position.y * minor / viewport, 0.0, 1.0);
}`;
  const FRAG = `#version 300 es
precision highp float; in vec4 vColor; in vec2 vPosition; out vec4 fragColor;
void main() { float A = -dot(vPosition, vPosition); if (A < -4.0) discard; float B = exp(A) * vColor.a; fragColor = vec4(B * vColor.rgb, B); }`;

  // the sort runs in a worker built from this very function's source
  function sorter() {
    let positions = null, count = 0, lastView = null;
    self.onmessage = (e) => {
      if (e.data.positions) { positions = e.data.positions; count = e.data.count; lastView = null; return; }
      const v = e.data.view;
      if (!positions) return;
      if (lastView) {
        const dot = lastView[2] * v[2] + lastView[6] * v[6] + lastView[10] * v[10];
        const moved = Math.abs(lastView[14] - v[14]) + Math.abs(lastView[12] - v[12]) + Math.abs(lastView[13] - v[13]);
        if (Math.abs(dot - 1) < 0.0005 && moved < 0.01) return;
      }
      lastView = v;
      const order = DEPTH_ORDER(positions, count, v);
      self.postMessage({ order }, [order.buffer]);
    };
  }

  function startGL(buffer) {
    const canvas = $("sv-canvas");
    canvas.hidden = false;
    const gl = canvas.getContext("webgl2", { antialias: false, premultipliedAlpha: true });
    if (!gl) { $("sv-status").textContent = "WebGL2 indisponible dans ce navigateur."; return; }
    const n = splatCount(buffer), f = new Float32Array(buffer), u8 = new Uint8Array(buffer);
    const W = 2048, H = Math.max(1, Math.ceil((2 * n) / W));
    const tex = new Uint32Array(W * H * 4), tf = new Float32Array(tex.buffer), pos = new Float32Array(3 * n);
    const half = (() => {           // float -> IEEE half bits
      const fb = new Float32Array(1), ib = new Int32Array(fb.buffer);
      return (v) => {
        fb[0] = v; const x = ib[0], s = (x >> 16) & 0x8000, e = ((x >> 23) & 0xff) - 112, m = x & 0x7fffff;
        if (e <= 0) return s; if (e > 30) return s | 0x7c00; return s | (e << 10) | (m >> 13);
      };
    })();
    for (let i = 0; i < n; i++) {
      const o = (i * ROW) / 4;
      pos[3 * i] = f[o]; pos[3 * i + 1] = f[o + 1]; pos[3 * i + 2] = f[o + 2];
      tf[8 * i] = f[o]; tf[8 * i + 1] = f[o + 1]; tf[8 * i + 2] = f[o + 2];
      const q = [0, 1, 2, 3].map((k) => (u8[i * ROW + 28 + k] - 128) / 128);
      const c = covariance([f[o + 3], f[o + 4], f[o + 5]], q);
      tex[8 * i + 4] = half(c[0]) | (half(c[1]) << 16);
      tex[8 * i + 5] = half(c[2]) | (half(c[3]) << 16);
      tex[8 * i + 6] = half(c[4]) | (half(c[5]) << 16);
      tex[8 * i + 7] = u8[i * ROW + 24] | (u8[i * ROW + 25] << 8) | (u8[i * ROW + 26] << 16) | (u8[i * ROW + 27] << 24);
    }
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
    const prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog); gl.useProgram(prog);
    gl.disable(gl.DEPTH_TEST); gl.enable(gl.BLEND);
    gl.blendFuncSeparate(gl.ONE_MINUS_DST_ALPHA, gl.ONE, gl.ONE_MINUS_DST_ALPHA, gl.ONE);
    gl.blendEquationSeparate(gl.FUNC_ADD, gl.FUNC_ADD);
    const quad = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-2, -2, 2, -2, 2, 2, -2, 2]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(prog, "position");
    gl.enableVertexAttribArray(aPos); gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);
    const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32UI, W, H, 0, gl.RGBA_INTEGER, gl.UNSIGNED_INT, tex);
    gl.uniform1i(gl.getUniformLocation(prog, "u_tex"), 0);
    const idxBuf = gl.createBuffer(), aIdx = gl.getAttribLocation(prog, "index");
    gl.enableVertexAttribArray(aIdx); gl.bindBuffer(gl.ARRAY_BUFFER, idxBuf);
    gl.vertexAttribIPointer(aIdx, 1, gl.INT, false, 0, 0); gl.vertexAttribDivisor(aIdx, 1);
    const U = (k) => gl.getUniformLocation(prog, k);
    const src = `${depthOrder.toString()}\nconst DEPTH_ORDER = depthOrder;\n(${sorter.toString()})();`;
    const worker = new Worker(URL.createObjectURL(new Blob([src], { type: "text/javascript" })));
    let drawn = 0;
    worker.onmessage = (e) => { gl.bindBuffer(gl.ARRAY_BUFFER, idxBuf); gl.bufferData(gl.ARRAY_BUFFER, e.data.order, gl.DYNAMIC_DRAW); drawn = e.data.order.length; };
    worker.postMessage({ positions: pos, count: n });
    S.gl = { gl, prog, U, worker, get drawn() { return drawn; } };
    const frame = () => {
      const dpr = Math.min(2, window.devicePixelRatio || 1), w = canvas.clientWidth * dpr, h = canvas.clientHeight * dpr;
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      move();
      const fy = h / (2 * Math.tan((S.fov * Math.PI) / 360)), fx = fy;
      const view = viewMatrix(S.R, S.pos);
      gl.viewport(0, 0, w, h);
      gl.uniformMatrix4fv(U("projection"), false, projectionMatrix(fx, fy, w, h));
      gl.uniformMatrix4fv(U("view"), false, view);
      gl.uniform2fv(U("focal"), [fx, fy]); gl.uniform2fv(U("viewport"), [w, h]);
      worker.postMessage({ view });
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      if (drawn) gl.drawArraysInstanced(gl.TRIANGLE_FAN, 0, 4, drawn);
      S.raf = requestAnimationFrame(frame);
    };
    frame();
  }

  // free movement: ZQSD / WASD on the ground plane, R/F (or E/X) up and down
  function move() {
    if (!S.R || !S.keys.size) return;
    const sp = S.keys.has("Shift") ? 0.6 : 0.15, f = [S.R[2], S.R[5], 0], r = [S.R[0], S.R[3], 0];
    const nf = Math.hypot(f[0], f[1]) || 1, nr = Math.hypot(r[0], r[1]) || 1;
    const k = (a, b) => (S.keys.has(a) || S.keys.has(b) ? 1 : 0);
    const fw = k("z", "w") - k("s", "s"), rt = k("d", "d") - k("q", "a"), up = k("r", "e") - k("f", "x");
    S.pos[0] += sp * (fw * f[0] / nf + rt * r[0] / nr); S.pos[1] += sp * (fw * f[1] / nf + rt * r[1] / nr); S.pos[2] += sp * up;
  }

  function bindControls() {
    const cv = $("sv-canvas");
    let drag = null;
    cv.addEventListener("pointerdown", (e) => { drag = [e.clientX, e.clientY]; cv.setPointerCapture(e.pointerId); });
    cv.addEventListener("pointerup", () => { drag = null; });
    cv.addEventListener("pointermove", (e) => {
      if (!drag || !S.R) return;
      const k = (S.fov / 70) * 0.004;
      S.R = pitch(yaw(S.R, -(e.clientX - drag[0]) * k), -(e.clientY - drag[1]) * k);
      drag = [e.clientX, e.clientY];
    });
    cv.addEventListener("wheel", (e) => { e.preventDefault(); S.fov = Math.max(25, Math.min(110, S.fov + e.deltaY * 0.03)); }, { passive: false });
    window.addEventListener("keydown", (e) => {
      if (e.target.tagName === "INPUT") return;
      if (e.key === "ArrowRight") goCapture(stepCapture(S.cameras, S.cam, 1));
      else if (e.key === "ArrowLeft") goCapture(stepCapture(S.cameras, S.cam, -1));
      else S.keys.add(e.key.length === 1 ? e.key.toLowerCase() : e.key);
    });
    window.addEventListener("keyup", (e) => S.keys.delete(e.key.length === 1 ? e.key.toLowerCase() : e.key));
    $("sv-prev").onclick = () => goCapture(stepCapture(S.cameras, S.cam, -1));
    $("sv-next").onclick = () => goCapture(stepCapture(S.cameras, S.cam, 1));
    $("sv-photo").onclick = () => $("sv-photo").classList.toggle("big");
    $("sv-back").onclick = () => {
      cancelAnimationFrame(S.raf);
      if (S.gl) { S.gl.worker.terminate(); S.gl = null; }
      $("sv-view").hidden = true; $("sv-main").hidden = false; S.map.invalidateSize();
    };
    $("sv-requeue").onclick = async () => {
      try { await call("/scans/" + S.scan.scan_id + "/requeue", "POST"); $("sv-status").textContent = "Remis en file : la reconstruction sera refaite."; }
      catch (e) { $("sv-status").textContent = "Impossible de retraiter (originaux supprimés ?)."; }
    };
  }

  $("sv-login").addEventListener("submit", login);
  bindControls();
  if (S.token) login();
})();
