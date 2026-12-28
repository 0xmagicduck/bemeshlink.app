// The picture after the scene is drawn: depth of field, the glow of what shines, the tones of film, a dissolve.
import { DepthTexture, HalfFloatType, LinearFilter, Mesh, OrthographicCamera, PlaneGeometry, Scene, ShaderChunk, ShaderMaterial, Vector2, WebGLRenderTarget } from "three";

// the picture is kept with its brightness folded under 1, so that the samples of an edge against the sky average as the eye does
ShaderChunk.colorspace_fragment += "\ngl_FragColor.rgb /= 1.0 + max( gl_FragColor.r, max( gl_FragColor.g, gl_FragColor.b ) );";
const UNFOLD = "vec3 unfold( vec3 c ) { return c / max( 0.004, 1.0 - max( c.r, max( c.g, c.b ) ) ); }";
const VERTEX = "varying vec2 at; void main() { at = uv; gl_Position = vec4( position.xy, 0.0, 1.0 ); }";
const DEPTH = /* glsl */`
uniform sampler2D depth; uniform vec4 lens;      // near, far, metres in focus, strength
float metres( vec2 p ) { return lens.x * lens.y / ( lens.y - texture2D( depth, p ).r * ( lens.y - lens.x ) ); }
float blur( float z ) { return clamp( ( z - lens.z ) / z * lens.w, -1.0, 1.0 ); }`;

const passes = {
  // half the size, how blurred in alpha; brightest texels held back so that they do not flicker
  half: [`uniform sampler2D from; uniform vec2 texel; varying vec2 at; ${DEPTH} ${UNFOLD}
    void main() { vec3 sum = vec3( 0.0 ); float all = 0.0, much = 0.0;
      for ( int i = 0; i < 4; i ++ ) { vec2 p = at + texel * ( vec2( i % 2, i / 2 ) - 0.5 ); much += blur( metres( p ) ); vec3 c = min( unfold( texture2D( from, p ).rgb ), vec3( 24.0 ) ); float w = 1.0 / ( 1.0 + max( c.r, max( c.g, c.b ) ) ); sum += c * w; all += w; }
      gl_FragColor = vec4( sum / all, much / 4.0 ); }`, { from: null, depth: null, lens: null, texel: null }],
  // a disc of 28 samples; a sharp one in front never bleeds on what is behind it
  disc: [`uniform sampler2D from; uniform vec2 texel; uniform float widest; varying vec2 at;
    void main() { vec4 here = texture2D( from, at ); vec3 sum = here.rgb; float all = 1.0, mine = abs( here.a ), most = mine;
      for ( int i = 1; i < 28; i ++ ) { float r = sqrt( float( i ) / 28.0 ), a = float( i ) * 2.39996323;
        vec4 c = texture2D( from, at + vec2( cos( a ), sin( a ) ) * r * widest * texel );
        float reach = c.a < 0.0 ? - c.a : min( c.a, max( mine, c.a * step( c.a, here.a + 0.02 ) ) ), w = smoothstep( r - 0.18, r + 0.05, reach );
        sum += c.rgb * w; all += w; most = max( most, w * ( c.a < 0.0 ? - c.a : 0.0 ) ); }
      gl_FragColor = vec4( sum / all, most ); }`, { from: null, texel: null, widest: 0 }],
  down: [`uniform sampler2D from; uniform vec2 texel; uniform float least; varying vec2 at;
    vec3 tap( float x, float y ) { return texture2D( from, at + vec2( x, y ) * texel ).rgb; }
    void main() { vec3 c = tap( 0.0, 0.0 ) * 0.25 + ( tap( -1.0, -1.0 ) + tap( 1.0, -1.0 ) + tap( -1.0, 1.0 ) + tap( 1.0, 1.0 ) ) * 0.125 + ( tap( -2.0, 0.0 ) + tap( 2.0, 0.0 ) + tap( 0.0, -2.0 ) + tap( 0.0, 2.0 ) ) * 0.0625;
      float l = max( c.r, max( c.g, c.b ) ); gl_FragColor = vec4( c * ( least > 0.0 ? smoothstep( least, least * 2.5, l ) : 1.0 ), 1.0 ); }`, { from: null, texel: null, least: 0 }],
  up: [`uniform sampler2D from, wide; uniform vec2 texel; varying vec2 at;
    void main() { vec3 c = vec3( 0.0 ); for ( int i = 0; i < 9; i ++ ) { vec2 d = vec2( i % 3 - 1, i / 3 - 1 ); c += texture2D( wide, at + d * texel ).rgb * ( 2.0 - abs( d.x ) ) * ( 2.0 - abs( d.y ) ); }
      gl_FragColor = vec4( texture2D( from, at ).rgb + c / 16.0, 1.0 ); }`, { from: null, wide: null, texel: null }],
  mean: [`uniform sampler2D from; uniform vec2 texel; varying vec2 at;
    void main() { vec2 o = vec2( -0.5, 1.5 ); gl_FragColor = 0.25 * ( texture2D( from, at + o.xx * texel ) + texture2D( from, at + o.yx * texel ) + texture2D( from, at + o.xy * texel ) + texture2D( from, at + o.yy * texel ) ); }`, { from: null, texel: null }],
  // the sun in the air: how much of it each pixel's ray crosses inside the room, seen through the shadow map of the windows
  beams: [`uniform sampler2DShadow panes; uniform mat4 toPanes, toRoom; uniform vec3 towards; uniform vec2 open; varying vec2 at; ${DEPTH}
    void main() { vec3 ray = mat3( toRoom ) * vec3( ( at * 2.0 - 1.0 ) * open, -1.0 ), from = toRoom[ 3 ].xyz; float far = min( metres( at ), 12.0 ), sum = 0.0;
      ivec2 g = ivec2( gl_FragCoord.xy ) & 3, h = g >> 1; g &= 1; float n = ( float( ( ( g.x ^ g.y ) * 2 + g.y ) * 4 + ( h.x ^ h.y ) * 2 + h.y ) + 0.5 ) / 16.0;      // each square of 4 x 4 holds all 16 starts; mean() takes the square
      for ( int i = 0; i < 28; i ++ ) { vec3 p = from + ray * far * ( float( i ) + n ) / 28.0;
        if ( abs( p.x ) < 4.95 && p.y < 3.35 && abs( p.z - 0.2 ) < 3.65 ) sum += texture( panes, ( toPanes * vec4( p, 1.0 ) ).xyz ); }
      float ahead = dot( normalize( ray ), towards ); gl_FragColor = vec4( vec3( sum / 28.0 * far * length( ray ) * 0.8 / pow( 1.2 - 0.9 * ahead, 1.5 ) ), 1.0 ); }`,
    { panes: null, toPanes: null, toRoom: null, towards: null, open: null, depth: null, lens: null }],
  last: [`uniform sampler2D from, soft, glow, before, air; uniform vec3 sun; uniform float glows, blurs, fade, time, dim; uniform vec2 size; uniform vec3 tint; varying vec2 at; ${DEPTH} ${UNFOLD}
    ${ShaderChunk.tonemapping_pars_fragment}
    void main() { vec3 o = vec3( 1.0 / size, 0.0 ) * 1.2; vec4 s = 0.25 * ( texture2D( soft, at + o.xz ) + texture2D( soft, at - o.xz ) + texture2D( soft, at + o.zy ) + texture2D( soft, at - o.zy ) ); vec3 c = unfold( texture2D( from, at ).rgb );
      if ( blurs > 0.0 ) { float much = 0.0;      // around the pixel, or an edge against a blurred sky has stairs
        for ( int i = 0; i < 9; i ++ ) much += smoothstep( 0.08, 0.45, max( max( 0.0, blur( metres( at + vec2( i % 3 - 1, i / 3 - 1 ) * 0.8 / size ) ) ), s.a ) );
        c = mix( c, s.rgb, much / 9.0 ); }
      c += texture2D( glow, at ).rgb * glows + texture2D( air, at ).r * sun; vec2 d = ( at - 0.5 ) * vec2( min( 1.0, size.x / size.y ), min( 1.0, size.y / size.x ) );
      c *= tint * ( 1.0 - 0.55 * smoothstep( 0.1, 0.75, dot( d, d ) * 2.0 ) ) ;
      c = AgXToneMapping( c );
      float l = dot( c, vec3( 0.2126, 0.7152, 0.0722 ) ); c = max( vec3( 0.0 ), mix( vec3( l ), c, 1.22 ) ); c = pow( c, vec3( 1.22 ) ) * 1.1;      // AgX is flat by design: some contrast and colour back
      c = mix( c * 12.92, 1.055 * pow( max( c, vec3( 0.0031308 ) ), vec3( 0.41667 ) ) - 0.055, step( 0.0031308, c ) );
      float n = fract( sin( dot( gl_FragCoord.xy + time, vec2( 12.9898, 78.233 ) ) ) * 43758.5453 ) - 0.5;
      c += n * mix( 0.022, 0.008, l );
      c = mix( c, texture2D( before, at ).rgb, fade ) * dim; gl_FragColor = vec4( c, 1.0 ); }`,
    { from: null, soft: null, glow: null, before: null, air: null, sun: null, depth: null, lens: null, glows: 0.09, blurs: 0, fade: 0, time: 0, dim: 1, size: null, tint: null, toneMappingExposure: 1 }],
};

export class Film {
  constructor(renderer) {
    this.renderer = renderer;
    this.quad = new Mesh(new PlaneGeometry(2, 2));
    this.quad.frustumCulled = false;
    this.stage = new Scene(); this.stage.add(this.quad);
    this.flat = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
    this.pass = Object.fromEntries(Object.entries(passes).map(([name, [fragmentShader, values]]) => [name, new ShaderMaterial({
      vertexShader: VERTEX, fragmentShader, depthTest: false, depthWrite: false,
      uniforms: Object.fromEntries(Object.entries(values).map(([k, value]) => [k, { value }])) })]));
    this.targets = [];
    this.lens = [0.1, 40, 5, 0];
    this.glows = true; this.fade = 0; this.kept = false;
  }
  target(w, h, more) {
    const t = new WebGLRenderTarget(Math.max(1, Math.round(w)), Math.max(1, Math.round(h)), { type: HalfFloatType, minFilter: LinearFilter, magFilter: LinearFilter, depthBuffer: false, ...more });
    this.targets.push(t);
    return t;
  }
  /** Pixels of the picture; blurs: with the depth of field. */
  size(w, h, { blurs, samples, air }) {
    this.free();
    this.w = w; this.h = h; this.blurs = blurs;
    this.air = air && [0, 1].map(() => this.target(w / 4, h / 4));
    this.full = this.target(w, h, { depthBuffer: true, samples, depthTexture: new DepthTexture(w, h) });
    this.half = this.target(w / 2, h / 2);
    if (blurs) this.disc = this.target(w / 2, h / 2);
    this.glow = [4, 8, 16, 32].map((k) => [this.target(w / k, h / k), this.target(w / k, h / k)]);
    this.before = this.target(w, h, { type: undefined });
    this.kept = false;
  }
  draw(name, to, values) {
    const material = this.pass[name];
    for (const [k, v] of Object.entries(values)) material.uniforms[k].value = v;
    this.quad.material = material;
    this.renderer.setRenderTarget(to);
    this.renderer.render(this.stage, this.flat);
  }
  /** Keeps the picture on screen, to dissolve from it into the next one. */
  keep() { if (this.kept) { this.finish(this.before); this.fade = 1; } }
  /** sun: {map, matrix, towards, colour}, for the light in the air. */
  render(scene, camera, { exposure, tint, focus, open, time, dim, glow, sun }) {
    const { renderer } = this, texel = (t) => new Vector2(1 / t.width, 1 / t.height);
    this.lens = [camera.near, camera.far, focus, open];
    renderer.setRenderTarget(this.full);
    renderer.render(scene, camera);
    this.draw("half", this.half, { from: this.full.texture, depth: this.full.depthTexture, lens: this.lens, texel: texel(this.full) });
    if (this.blurs) this.draw("disc", this.disc, { from: this.half.texture, texel: texel(this.half), widest: this.h / 130 });
    if (this.glows) {
      this.glow.forEach(([t], i) => { const from = i ? this.glow[i - 1][0] : this.half; this.draw("down", t, { from: from.texture, texel: texel(from), least: i ? 0 : 1.1 / exposure }); });
      for (let i = this.glow.length - 2; i >= 0; i--) { const wide = this.glow[i + 1][i + 2 === this.glow.length ? 0 : 1]; this.draw("up", this.glow[i][1], { from: this.glow[i][0].texture, wide: wide.texture, texel: texel(wide) }); }
    }
    const airy = this.air && sun, up = Math.tan(camera.fov * Math.PI / 360);
    if (airy) {
      this.draw("beams", this.air[0], { panes: sun.map, toPanes: sun.matrix, toRoom: camera.matrixWorld, towards: sun.towards, open: new Vector2(up * camera.aspect, up), depth: this.full.depthTexture, lens: this.lens });
      this.draw("mean", this.air[1], { from: this.air[0].texture, texel: texel(this.air[0]) });
    }
    this.look = { exposure, tint, time, dim, glows: this.glows ? glow : 0, air: airy ? this.air[1].texture : null, sun: airy ? sun.colour : [0, 0, 0] };
    this.finish(null);
    this.kept = true;
  }
  /** The scene drawn for its shadows only. */
  once(scene, camera) { this.renderer.setRenderTarget(this.glow.at(-1)[0]); this.renderer.render(scene, camera); }
  finish(to) {
    const { exposure, ...look } = this.look;
    this.draw("last", to, { ...look, from: this.full.texture, soft: (this.blurs ? this.disc : this.half).texture, glow: this.glow[0][1].texture, before: to ? null : this.before.texture, depth: this.full.depthTexture, lens: this.lens,
      blurs: this.blurs ? 1 : 0, fade: to ? 0 : this.fade, size: new Vector2(this.w, this.h), toneMappingExposure: exposure });
  }
  free() { for (const t of this.targets) { t.depthTexture?.dispose(); t.dispose(); } this.targets = []; }
  close() { this.free(); this.quad.geometry.dispose(); Object.values(this.pass).forEach((m) => m.dispose()); }
}
