// The WebGL2 parts that the repeaters of the map (depth.js), a scanned one (scanned.js) and the scenery (living.js) share.
export const COMMON = `precision highp float; uniform mat4 u_matrix; uniform float u_px; uniform float u_metre; uniform float u_lift;`;
// its depth is that of a point a few pixels nearer to the eye: on a slope the ground would cut the plate and the shadow
export const PLACE = `uniform vec3 u_eye; vec4 place(vec3 at) { vec4 p = u_matrix * vec4(at, 1.0), q = u_matrix * vec4(at + vec3(u_eye.x, -u_eye.y, u_eye.z) * 10.0 * u_px, 1.0); p.z = q.z / q.w * p.w; return p; }`;

/** What every program here is built and fed with. */
export function tools(gl) {
  function compile([vs, fs]) {
    const program = gl.createProgram(), uniforms = {}, attributes = {};
    for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(type); gl.shaderSource(s, source); gl.compileShader(s); gl.attachShader(program, s); }
    gl.linkProgram(program);
    const linked = gl.getProgramParameter(program, gl.LINK_STATUS);
    if (!linked) console.warn("atlas 3D:", gl.getProgramInfoLog(program), ...gl.getAttachedShaders(program).map((s) => gl.getShaderInfoLog(s)));
    for (let i = gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i--;) { const { name } = gl.getActiveUniform(program, i); uniforms[name] = gl.getUniformLocation(program, name); }
    for (let i = gl.getProgramParameter(program, gl.ACTIVE_ATTRIBUTES); i--;) { const { name } = gl.getActiveAttrib(program, i); if (!name.startsWith("gl_")) attributes[name] = gl.getAttribLocation(program, name); }
    return { program, linked, uniforms, attributes };
  }
  // the attributes of one buffer, [name, size]…, once per instance or per vertex, from its byte `start`
  function bind({ attributes }, buffer, fields, divisor, start = 0) {
    const stride = fields.reduce((sum, [, size, , bytes = 4 * size]) => sum + bytes, 0);
    let offset = start;
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    for (const [name, size, type = gl.FLOAT, bytes = 4 * size] of fields) {
      const at = attributes[name];
      if (at !== undefined) { gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, size, type, false, stride, offset); gl.vertexAttribDivisor(at, divisor); }
      offset += bytes;
    }
  }
  const release = ({ attributes }) => { for (const at of Object.values(attributes)) { gl.vertexAttribDivisor(at, 0); gl.disableVertexAttribArray(at); } };
  return { compile, bind, release };
}

/** Where render.py published a file of the map (<html data-map-assets>); undefined for what this site does not have. */
export const addressOf = (name) => JSON.parse(document.documentElement.dataset.mapAssets || "{}")[name];
/** The bytes of a deflated file. */
export const inflated = (url, name = url) => fetch(url).then(async (r) => {
  if (!r.ok) throw new Error(`${name}: ${r.status}`);
  return new Uint8Array(await new Response(r.body.pipeThrough(new DecompressionStream("deflate"))).arrayBuffer());
});
