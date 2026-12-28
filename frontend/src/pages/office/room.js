// The room: its anchors, its baked light by day and in the evening, and what moves in it (chairs, lamps, screens, flaps,
// clock, letter). Its light was computed in Blender: here people only take some of it away, by their shadow and by being near.
import { AdditiveBlending, BoxGeometry, BufferGeometry, CanvasTexture, Color, DoubleSide, ExtrudeGeometry, Float32BufferAttribute, Group, Mesh, MeshBasicMaterial, MeshStandardMaterial, PlaneGeometry, Points, PointsMaterial, Quaternion, SRGBColorSpace, ShaderChunk, Shape, Vector3, Vector4 } from "three";
import { maps } from "./load.js";
import { AGENTS } from "./story.js";

export const NEAR = Array.from({ length: 17 }, () => new Vector4(0, -9, 0, 0));      // feet and hips of the people, two hands: x, y, z, radius
export const named = (node) => node.userData.name || node.name;
const nothing = () => ({ value: new Vector4(0, -9, 0, 0) });
const smooth = (t) => { t = Math.max(0, Math.min(1, t)); return t * t * (3 - 2 * t); };

const LIGHT = /* glsl */`
vec3 geometryPosition = - vViewPosition, geometryNormal = normal, geometryViewDir = normalize( vViewPosition ), geometryClearcoatNormal = vec3( 0.0 ), clearcoatRadiance = vec3( 0.0 );
material.dfg = textureLod( dfgLUT, vec2( material.roughness, saturate( dot( geometryNormal, geometryViewDir ) ) ), 0.0 ).rg;
vec3 place = ( ( vec4( geometryPosition, 1.0 ) - viewMatrix[ 3 ] ) * viewMatrix ).xyz, facing = transformNormalByInverseViewMatrix( geometryNormal, viewMatrix );
float open = 1.0, kept = 1.0;
for ( int i = 0; i < ${NEAR.length}; i ++ ) { vec3 d = nearby[ i ].xyz - place; float l = dot( d, d ), r = nearby[ i ].w; open *= 1.0 - 0.85 * saturate( dot( facing, d ) / sqrt( l ) * 0.8 + 0.2 ) * min( 1.0, r * r / l ); }
vec3 irradiance = texture2D( lightMap, vLightMapUv ).rgb * lightMapIntensity * open;
// somebody stands in the light: the baked sun is taken away where it came in, and a little of the rest
#if defined( USE_SHADOWMAP ) && NUM_DIR_LIGHT_SHADOWS > 1
	DirectionalLightShadow falls = directionalLightShadows[ 0 ], through = directionalLightShadows[ 1 ];
	float gone = receiveShadow ? 1.0 - getShadow( directionalShadowMap[ 0 ], falls.shadowMapSize, 1.0, falls.shadowBias, falls.shadowRadius, vDirectionalShadowCoord[ 0 ] ) : 0.0, slant = saturate( dot( geometryNormal, directionalLights[ 0 ].direction ) );
	// near the windows' light, a little past its edge: the bake and the shadow map do not draw the same one
	float bathed = gone > 0.0 ? smoothstep( 0.0, 0.35, getShadow( directionalShadowMap[ 1 ], through.shadowMapSize, 1.0, through.shadowBias, through.shadowRadius * 4.0, vDirectionalShadowCoord[ 1 ] ) ) : 0.0;
	float lies = dot( irradiance, vec3( 0.33 ) ) + 0.001, full = dot( directionalLights[ 0 ].color, vec3( 0.33 ) );
	kept = 1.0 - shade * gone * smoothstep( 0.0, 0.35, slant );
	irradiance *= mix( 1.0, min( 1.0, max( lies - full * slant, full * 0.22 ) / lies ), gone * bathed ) * kept;
#endif
vec3 toBeacon = beacon.xyz - place;
irradiance += vec3( 1.0, 0.62, 0.25 ) * beacon.w * saturate( dot( facing, normalize( toBeacon ) ) * 0.7 + 0.3 ) / ( 0.02 + dot( toBeacon, toBeacon ) );
// what the room mirrors, seen from where it is mirrored and not from the middle of the room
vec3 ray = transformDirectionByInverseViewMatrix( reflect( - geometryViewDir, geometryNormal ), viewMatrix );
vec3 far = max( ( walls[ 1 ] - place ) / ray, ( walls[ 0 ] - place ) / ray );
ray = place + ray * max( 0.0, min( far.x, min( far.y, far.z ) ) ) - walls[ 2 ];
vec3 radiance = textureLod( envMap, normalize( ray ), roughnessToMip( material.roughness ) ).rgb * envMapIntensity;
// a lamp hangs in the room, not on its walls: on the floor and the desks its mirror image would be a stain in the wrong place
if ( facing.y > 0.9 ) radiance = min( radiance, glare );
radiance *= open * kept * smoothstep( 0.0, dim, dot( irradiance, vec3( 0.33 ) ) );
`;

/** What the materials of the room share: how much of the light that is not the sun a person takes, the light below which
    nothing is mirrored, the brightest thing a floor mirrors, where the walls are and from where the room was pictured, the small light on the outbox. */
export const shared = { nearby: { value: NEAR }, shade: { value: 0.2 }, dim: { value: 0.9 }, glare: { value: 9 }, walls: { value: [new Vector3(-5, 0, -3.5), new Vector3(5, 3.4, 3.9), new Vector3(0, 1.45, 0.4)] }, beacon: nothing() };

function baked(material) {
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, shared);
    shader.fragmentShader = shader.fragmentShader.replace("void main() {", `uniform vec4 nearby[ ${NEAR.length} ]; uniform float shade, dim, glare; uniform vec3 walls[ 3 ]; uniform vec4 beacon;\nvoid main() {`)
      .replace("#include <lights_fragment_begin>", LIGHT).replace("#include <lights_fragment_maps>", "");
  };
  material.customProgramCacheKey = () => "baked";
  material.shadowSide = DoubleSide;                          // faces nobody can see are not in the file: a desk has a top and no underside
  return material;
}

// the sun on people: what the window frames, the walls and the furniture let through of it (the second shadow map), then their own shadows
const SUN = ShaderChunk.lights_fragment_begin.replace("i < NUM_DIR_LIGHTS", "i < 1").replace(/(directLight\.color \*= [^;]*vDirectionalShadowCoord\[ i \] \) : 1\.0;)/, (line) => `${line}
		directLight.color *= receiveShadow ? getShadow( directionalShadowMap[ 1 ], directionalLightShadows[ 1 ].shadowMapSize, 1.0, directionalLightShadows[ 1 ].shadowBias, directionalLightShadows[ 1 ].shadowRadius, vDirectionalShadowCoord[ 1 ] ) : 1.0;`);

/** Light on people: the sun where it comes in; less light near the floor and under a desk; through skin, some red past the edge of the shadow. */
export function lit(material, desk = nothing(), skin = false) {
  material.onBeforeCompile = (shader) => {
    shader.uniforms.desk = desk;
    shader.fragmentShader = shader.fragmentShader.replace("void main() {", "uniform vec4 desk;\nvoid main() {").replace("#include <lights_fragment_begin>", SUN)
      .replace("#include <lights_fragment_maps>", /* glsl */`#include <lights_fragment_maps>
        vec3 place = ( ( vec4( geometryPosition, 1.0 ) - viewMatrix[ 3 ] ) * viewMatrix ).xyz;
        float under = 1.0 - desk.w * smoothstep( 0.8, 0.62, place.y ) * smoothstep( 0.0, 0.3, dot( place.xz - desk.xy, vec2( sin( desk.z ), cos( desk.z ) ) ) );
        float low = mix( 0.55, 1.0, smoothstep( 0.0, 1.05, place.y ) ) * mix( 0.6, 1.0, under );
        irradiance *= low; radiance *= low; reflectedLight.directDiffuse *= mix( 0.12, 1.0, under ); reflectedLight.directSpecular *= under;`);
    if (skin) shader.fragmentShader = shader.fragmentShader.replace("#include <lights_physical_pars_fragment>", `#include <lights_physical_pars_fragment>
      void RE_Direct_Skin( const in IncidentLight directLight, const in vec3 geometryPosition, const in vec3 geometryNormal, const in vec3 geometryViewDir, const in vec3 geometryClearcoatNormal, const in PhysicalMaterial material, inout ReflectedLight reflectedLight ) {
        RE_Direct_Physical( directLight, geometryPosition, geometryNormal, geometryViewDir, geometryClearcoatNormal, material, reflectedLight );
        float d = dot( geometryNormal, directLight.direction );
        reflectedLight.directDiffuse += max( vec3( 0.0 ), smoothstep( -0.35, 0.25, d ) - saturate( d ) ) * vec3( 0.15, 0.055, 0.035 ) * directLight.color * BRDF_Lambert( material.diffuseContribution );
      }
      #undef RE_Direct
      #define RE_Direct RE_Direct_Skin`);
  };
  material.customProgramCacheKey = () => (skin ? "skin" : "cloth");
  return material;
}

// ---------------------------------------------------------------- the screens: shapes only, there are no words in the picture
class Display {
  constructor(seed) {
    this.canvas = Object.assign(document.createElement("canvas"), { width: 512, height: 288 });
    this.pen = this.canvas.getContext("2d");
    this.texture = new CanvasTexture(this.canvas);
    this.texture.colorSpace = SRGBColorSpace; this.texture.flipY = false;
    this.material = new MeshBasicMaterial({ map: this.texture });
    this.seed = seed; this.shown = "";
  }
  random(n) { const x = Math.sin(this.seed * 91.7 + n * 47.3) * 43758.5; return x - Math.floor(x); }
  /** mode: "rest", "write" (lines that grow), "web" (pages found, one after the other) or "data" (a map of dots); step: how far it is. */
  draw(mode, step) {
    const key = mode + step;
    if (key === this.shown) return;
    this.shown = key;
    const g = this.pen, bar = (x, y, w, h, c) => { g.fillStyle = c; g.beginPath(); g.roundRect(x, y, w, h, h / 2.4); g.fill(); };
    g.fillStyle = "#e7ebee"; g.fillRect(0, 0, 512, 288);
    g.fillStyle = "#22282d"; g.fillRect(0, 0, 92, 288);
    for (let i = 0; i < 6; i++) bar(14, 22 + i * 26, 30 + this.random(i) * 34, 8, i === 1 ? "#aeb9c2" : "#4a555e");
    if (mode === "data") {
      g.fillStyle = "#d3dbe0"; g.fillRect(110, 18, 250, 252);
      for (let i = 0; i < 46; i++) { const x = 122 + this.random(i) * 226, y = 30 + this.random(i + 90) * 228, on = i % 12 < step % 13; g.fillStyle = on ? "#1f7a8c" : "#9fb0ba"; g.beginPath(); g.arc(x, y, on ? 5 : 3.4, 0, 7); g.fill(); }
      for (let i = 0; i < 7; i++) bar(378, 30 + i * 34, 30 + this.random(i + 7) * 84 * Math.min(1, step / (i + 3)), 14, "#5d8894");
    } else if (mode === "web") {
      g.fillStyle = "#fbfcfc"; g.fillRect(0, 0, 512, 288);
      bar(24, 16, 360, 24, "#dde4e8"); bar(38, 24, 30 + Math.min(170, step * 34), 8, "#4b5963");
      for (let i = 0, down = Math.max(0, step - 9) * 20 % 480; i < 12; i++) if (step > 5 && i < step - 5) { const y = 62 + i * 58 - down; bar(24, y, 130 + this.random(i) * 150, 10, "#2b6cb0"); bar(24, y + 17, 270 + this.random(i + 20) * 80, 6, "#a4b0b8"); bar(24, y + 29, 170 + this.random(i + 40) * 160, 6, "#a4b0b8"); if (i % 3 === 1) { g.fillStyle = "#c3d3cc"; g.fillRect(406, y, 72, 42); } }
      g.fillStyle = "#fbfcfc"; g.fillRect(0, 0, 512, 12);
    } else {
      bar(112, 24, 150, 13, "#39444c");
      const lines = mode === "write" ? step : 9 + Math.floor(this.random(3) * 5);
      for (let i = 0; i < 26; i++) { const row = i % 13, column = i > 12 ? 1 : 0, start = Math.max(0, lines - 26); if (i + start < lines) bar(112 + column * 196, 56 + row * 17, 60 + this.random(i + start + 40) * 116, 7, i + start === lines - 1 ? "#4b5963" : "#98a5ae"); }
    }
    this.texture.needsUpdate = true;
  }
}

// ---------------------------------------------------------------- the letter: the one yellow thing in the room
function envelope() {
  const letter = new Group(), yellow = lit(new MeshStandardMaterial({ color: 0xfdda24, roughness: 0.62, transparent: true, emissive: 0xfdc400, emissiveIntensity: 0.06 })), w = 0.115, h = 0.081;
  const body = new Mesh(new BoxGeometry(w * 2, h * 2, 0.004), yellow), cover = new BufferGeometry();
  cover.setAttribute("position", new Float32BufferAttribute([-w, h, 0.0022, 0, -0.016, 0.0052, w, h, 0.0022, -w, -h, 0.0021, 0, 0.004, 0.0034, -w, h, 0.0021, w, -h, 0.0021, w, h, 0.0021, 0, 0.004, 0.0034], 3));
  cover.computeVertexNormals();
  const flap = new Mesh(cover, lit(yellow.clone()));
  flap.material.side = DoubleSide; flap.material.color.multiplyScalar(0.93);
  const page = Object.assign(document.createElement("canvas"), { width: 192, height: 272 }), g = page.getContext("2d");
  g.fillStyle = "#fbf8f0"; g.fillRect(0, 0, 192, 272); g.strokeStyle = "#5a6470"; g.lineWidth = 2.1; g.lineCap = "round";
  for (let i = 0; i < 12; i++) { const y = 40 + i * 17, end = i === 0 ? 90 : i === 5 || i === 11 ? 100 : 168; g.beginPath(); for (let x = 22; x < end; x += 2.5) { const up = Math.sin(x * 0.9 + i * 5) * 2.6 + Math.sin(x * 0.37 + i) * 1.6; if (Math.sin(x * 0.21 + i * 9) > 0.93) g.moveTo(x, y); else g.lineTo(x, y + up); } g.stroke(); }
  const map = new CanvasTexture(page); map.colorSpace = SRGBColorSpace;
  const sheet = new Mesh(new PlaneGeometry(0.148, 0.21, 6, 6), lit(new MeshStandardMaterial({ map, roughness: 0.9, side: DoubleSide, transparent: true })));
  for (let i = 0, p = sheet.geometry.attributes.position; i < p.count; i++) p.setZ(i, 0.003 + 0.09 * p.getY(i) ** 2 + 0.05 * p.getX(i) ** 2);     // it was folded
  sheet.geometry.computeVertexNormals();
  letter.add(body, flap, sheet);
  letter.traverse((o) => { o.castShadow = o.receiveShadow = !!o.isMesh; });
  return Object.assign(letter, { body, flap, sheet, visible: false });
}

// ---------------------------------------------------------------- the telephone: a base, a handset without a cord lying across it, a small light
const PHONE = { x: -0.53, z: 0.38, turn: 2.95 };             // on a desk, from the seat: on the right, turned to who sits there
function telephones(places) {
  const cream = new MeshStandardMaterial({ color: 0xc2b69d, roughness: 0.42 }), pad = Object.assign(document.createElement("canvas"), { width: 256, height: 168 }), g = pad.getContext("2d");
  g.fillStyle = "#b5a990"; g.fillRect(0, 0, 256, 168); g.fillStyle = "#2c3532"; g.beginPath(); g.roundRect(170, 8, 78, 60, 8); g.fill();
  for (let i = 0; i < 12; i++) { const x = 8 + (i % 3) * 52, y = 8 + Math.floor(i / 3) * 39; g.fillStyle = "#8f8674"; g.beginPath(); g.roundRect(x, y + 3, 44, 30, 8); g.fill(); g.fillStyle = "#3b4043"; g.beginPath(); g.roundRect(x, y, 44, 30, 8); g.fill(); }
  const map = new CanvasTexture(pad); map.colorSpace = SRGBColorSpace;
  const keys = new MeshStandardMaterial({ map, roughness: 0.6 }), under = new MeshBasicMaterial({ color: 0, alphaMap: disc(), transparent: true, opacity: 0.55, depthWrite: false });
  const long = (shape, wide, bevel) => new ExtrudeGeometry(shape, { depth: wide - 2 * bevel, bevelSize: bevel, bevelThickness: bevel, bevelOffset: -bevel, bevelSegments: 2, curveSegments: 6 }).translate(0, 0, bevel - wide / 2);
  const side = new Shape(), bar = new Shape();                // the base seen from its side, the handset from its long side
  side.moveTo(-0.085, 0).lineTo(0.085, 0).lineTo(0.085, 0.016).lineTo(-0.012, 0.045).lineTo(-0.085, 0.052).closePath();
  bar.moveTo(-0.1, 0).lineTo(-0.056, 0).quadraticCurveTo(-0.045, 0.017, -0.028, 0.018).lineTo(0.028, 0.018).quadraticCurveTo(0.045, 0.017, 0.056, 0).lineTo(0.1, 0).quadraticCurveTo(0.108, 0.03, 0.07, 0.036).quadraticCurveTo(0, 0.047, -0.07, 0.036).quadraticCurveTo(-0.108, 0.03, -0.1, 0);
  const base = long(side, 0.168, 0.006).rotateY(-Math.PI / 2), handset = long(bar, 0.046, 0.008).rotateY(-Math.PI / 2), face = new PlaneGeometry(0.146, 0.09).rotateX(0.29 - Math.PI / 2).translate(0, 0.0317, 0.037), foot = new PlaneGeometry(0.3, 0.3).rotateX(-Math.PI / 2).translate(0, 0.002, 0);
  const bulb = new BoxGeometry(0.018, 0.02, 0.096).translate(0.066, 0.043, -0.043);      // seen from in front and from behind
  return Object.fromEntries(places.map(([id, { at, turn }]) => {
    const phone = new Group(), light = new Mesh(bulb, new MeshStandardMaterial({ color: 0x7a5a2c, roughness: 0.3 })), lies = new Mesh(handset, cream), cased = [new Mesh(base, cream), new Mesh(face, keys), lies];
    phone.position.copy(at); phone.rotation.y = turn;
    phone.add(...cased, new Mesh(foot, under), light);
    phone.children.forEach((o) => { o.castShadow = o.geometry === base || o === lies; o.receiveShadow = true; });
    lies.position.set(0, 0.05, -0.05); lies.rotation.y = Math.PI / 2;
    return [id, { phone, light, cased, handset: lies, rest: { position: lies.position.clone(), quaternion: lies.quaternion.clone() }, up: 0 }];
  }));
}
const HELD = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), Math.PI / 2);      // in the hand of a call: y to the ear, x where the fingers point

// ---------------------------------------------------------------- the air around a lamp that is lit
let round;
function disc() {
  if (round) return round;
  const c = Object.assign(document.createElement("canvas"), { width: 64, height: 64 }), g = c.getContext("2d"), fade = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  for (let i = 0; i <= 8; i++) { const k = (1 - i / 8) ** 2 * 255; fade.addColorStop(i / 8, `rgb(${k},${k},${k})`); }
  g.fillStyle = fade; g.fillRect(0, 0, 64, 64);
  return round = new CanvasTexture(c);
}
function halo(o, size = 0.9) {
  const at = o.geometry.attributes.position, bulbs = [], v = new Vector3();         // the lamps of the ceiling are one piece: a bulb is what lies within a hand of the first point found
  for (let i = 0; i < at.count; i++) { v.fromBufferAttribute(at, i).applyMatrix4(o.matrixWorld); const found = bulbs.find((s) => s.at.distanceTo(v) < 0.3); if (found) { found.sum.add(v); found.n++; } else bulbs.push({ at: v.clone(), sum: v.clone(), n: 1 }); }
  return new Points(new BufferGeometry().setFromPoints(bulbs.map((s) => s.sum.divideScalar(s.n))), new PointsMaterial({ map: disc(), color: 0xffb060, size, blending: AdditiveBlending, transparent: true, depthWrite: false, opacity: 0 }));
}

const LEANT = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), 0.12), FLAT = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), -Math.PI / 2), SLOT = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), 0.16 - Math.PI / 2), ONE = new Vector3(1, 1, 1);
const a = new Vector3(), b = new Quaternion(), c = new Vector3(), axis = { x: new Vector3(1, 0, 0), y: new Vector3(0, 1, 0), z: new Vector3(0, 0, 1) };

export class Room {
  constructor(gltf, pictures) {
    this.scene = gltf.scene; this.pictures = pictures; this.about = gltf.scene.userData;     // about: the gain of each picture of light, the sun
    this.nodes = {}; this.anchors = {}; this.links = {}; this.solid = []; this.baked = []; this.views = []; this.lamps = {}; this.halos = {}; this.displays = {};
    this.full = new Uint8Array(200 * 68 * 148);              // squares of 5 cm with something in them
    this.scene.updateMatrixWorld(true);
    this.scene.traverse((o) => { (this.nodes[named(o)] ??= []).push(o); });       // a chair of two materials is two nodes of one name
    for (const [name, [o]] of Object.entries(this.nodes)) {
      const at = o.getWorldPosition(new Vector3()), turn = o.getWorldQuaternion(new Quaternion()), front = axis.z.clone().applyQuaternion(turn);
      this.anchors[name] = { x: at.x, y: at.y, z: at.z, at, quaternion: turn, front, turn: Math.atan2(front.x, front.z), fov: o.userData.fov, look: o.userData.look };
      if (name.startsWith("way.")) this.links[name.slice(4)] = [].concat(o.userData.to ?? []).map(String);
    }
    for (const id of AGENTS) {                               // Merle sits facing the one who asks
      const perch = this.anchors["perch." + id], seat = this.anchors["seat." + id];
      if (perch && seat) perch.turn = Math.atan2(seat.x - perch.x, seat.z - perch.z);
    }
    this.scene.traverse((o) => { if (o.isMesh) this.dress(o); });
    this.phones = telephones(["lotte", "bram", "ines", "victor"].filter((id) => this.anchors["letter." + id]).map((id) => {
      const seat = this.anchors["seat." + id], c = Math.cos(seat.turn), s = Math.sin(seat.turn), at = new Vector3(seat.x + PHONE.x * c + PHONE.z * s, this.anchors["letter." + id].y - 0.004, seat.z - PHONE.x * s + PHONE.z * c);
      return [id, this.anchors["phone." + id] = { x: at.x, y: at.y, z: at.z, at, turn: seat.turn + PHONE.turn }];
    }));
    for (const [id, { phone, light }] of Object.entries(this.phones)) { this.scene.add(phone); phone.updateMatrixWorld(true); this.lamps["phone." + id] = [light.material]; this.halos["phone." + id] = halo(light, 0.2); }
    this.moved = Object.fromEntries(["flap.in", "flap.out", "clock.hour", "clock.minute", ...AGENTS.map((id) => "chair." + id)].filter((n) => this.nodes[n]).map((n) => [n, { nodes: this.nodes[n], position: this.nodes[n][0].position.clone(), quaternion: this.nodes[n][0].quaternion.clone() }]));
    this.letter = envelope();
    this.scene.add(this.letter, this.wall(), ...Object.values(this.halos));
    this.from = { position: new Vector3(), quaternion: new Quaternion() }; this.lying = new Quaternion(); this.held = ""; this.open = 0; this.ajar = 0;
  }
  dress(o) {
    let name = "";
    for (let n = o; n && !name; n = n.parent) name = /^(?:screen|lamp)\.[a-z]+/.exec(named(n))?.[0] ?? "";
    const m = o.material, looks = maps(m, this.pictures);
    if (name.startsWith("screen.")) { const id = name.slice(7); this.displays[id] ??= new Display(AGENTS.indexOf(id) + 1); o.material = this.displays[id].material; return; }
    if (/view|sky|roofs/.test(m.name)) { o.material = new MeshBasicMaterial({ name: m.name }); this.views.push(o.material); return; }
    Object.assign(m, looks, looks.map && { color: new Color(0xffffff) }, looks.roughnessMap && { roughness: 1 }, looks.metalnessMap && { metalness: 1 });
    if (name.startsWith("lamp.")) { o.material = m.clone(); (this.lamps[name.slice(5)] ??= []).push(o.material); this.halos[name.slice(5)] = halo(o); }
    if (o.geometry.attributes.uv1 && !m.transparent) { if (!this.baked.includes(o.material)) this.baked.push(baked(o.material)); this.solid.push(o); if (!/^chair/.test(named(o.parent))) this.fill(o); }
    o.receiveShadow = true;
  }
  /** The wall behind the eye, which the file leaves out so that one looks in: seen from inside only, lit as the others are on average. */
  wall() {
    const flat = new PlaneGeometry(10, 3.4, 10, 5), at = flat.attributes.position, uv = flat.attributes.uv, colours = new Float32Array(at.count * 3);
    for (let i = 0; i < at.count; i++) { const x = at.getX(i), y = at.getY(i) + 1.7; uv.setXY(i, x * 0.06, -y * 0.06); colours.fill((0.45 + 0.55 * Math.sin(Math.min(1, y / 2.6 + 0.25) * Math.PI * 0.72)) * (1 - 0.35 * (x / 5) ** 4), i * 3, i * 3 + 3); }
    flat.setAttribute("color", new Float32BufferAttribute(colours, 3));
    this.back = new Mesh(flat.rotateY(Math.PI).translate(0, 1.7, 3.9), new MeshBasicMaterial({ map: this.pictures.brick ?? null, vertexColors: true }));
    return this.back;
  }
  /** Marks where this piece is, for what must not stand between the eye and what it looks at. */
  fill(o) {
    const at = o.geometry.attributes.position, index = o.geometry.index, n = index?.count ?? at.count, p = new Float32Array(at.count * 3);
    for (let i = 0; i < at.count; i++) a.fromBufferAttribute(at, i).applyMatrix4(o.matrixWorld).toArray(p, i * 3);
    for (let i = 0; i < n; i += 3) {
      const [k, l, m] = [0, 1, 2].map((j) => (index ? index.getX(i + j) : i + j) * 3), far = (x, y) => Math.hypot(p[x] - p[y], p[x + 1] - p[y + 1], p[x + 2] - p[y + 2]), cuts = Math.ceil(Math.max(far(k, l), far(l, m), far(m, k)) / 0.045);
      for (let s = 0; s <= cuts; s++) for (let t = 0; t <= cuts - s; t++) { const u = s / cuts, v = t / cuts, w = 1 - u - v, c = this.cell(p[k] * w + p[l] * u + p[m] * v, p[k + 1] * w + p[l + 1] * u + p[m + 1] * v, p[k + 2] * w + p[l + 2] * u + p[m + 2] * v); if (c >= 0) this.full[c] = 1; }
    }
  }
  cell(x, y, z) { const i = Math.floor(x * 20 + 100), j = Math.floor(y * 20), k = Math.floor(z * 20 + 70); return i < 0 || j < 0 || k < 0 || i > 199 || j > 67 || k > 147 ? -1 : (k * 68 + j) * 200 + i; }
  /** Whether furniture stands between two points; the last metres before the second one do not count. */
  between(from, to, short = 0.25) {
    const x = to.x - from.x, y = to.y - from.y, z = to.z - from.z, long = Math.hypot(x, y, z);
    for (let s = 0.1; s < long - short; s += 0.04) { const t = s / long, c = this.cell(from.x + x * t, from.y + y * t, from.z + z * t); if (c >= 0 && this.full[c]) return true; }
    return false;
  }
  /** Whether nothing stands within 25 cm of a point. */
  clear(p) {
    for (let x = -0.25; x < 0.3; x += 0.125) for (let y = -0.25; y < 0.3; y += 0.125) for (let z = -0.25; z < 0.3; z += 0.125) { const c = this.cell(p.x + x, p.y + y, p.z + z); if (c >= 0 && this.full[c]) return false; }
    return true;
  }
  /** The light of the day or of the evening. */
  light({ map, view, strength, seen, mirror, wall }) {
    for (const m of this.baked) { m.lightMap = map; m.lightMapIntensity = Math.PI * strength; m.envMapIntensity = mirror; m.needsUpdate = true; }
    this.back.material.color.copy(wall);
    for (const m of this.views) { m.map = view; m.color.setScalar(seen); m.needsUpdate = true; }
  }
  clock(now) {
    const [hour, minute] = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Brussels", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(now).split(":").map(Number);
    for (const [name, turn] of [["clock.hour", (hour % 12 + minute / 60) / 12], ["clock.minute", minute / 60]]) this.turned(name, axis.z, -turn * 2 * Math.PI);
  }
  turned(name, about, angle) { const m = this.moved[name]; if (m) for (const n of m.nodes) n.quaternion.copy(m.quaternion).multiply(b.setFromAxisAngle(about, angle)); }
  /** Chairs, lamps, screens, flaps and the letter as the story has them. hands: {agent: node that holds}. */
  update(dt, story, { hands, evening, busy }) {
    const { letter } = this, now = story.letter;
    for (const id of AGENTS) {
      const p = story.people[id], chair = this.moved["chair." + id], working = !!p.task || busy.has(id);
      if (chair) for (const n of chair.nodes) n.position.copy(chair.position).add(a.set(0, 0, -0.3 * smooth(p.chair)).applyQuaternion(chair.quaternion));
      this.shine(id, evening ? 6 : working ? 2.2 : 0, dt);
      const d = this.displays[id];
      if (d) {
        const what = p.task?.what, step = Math.floor(p.since * 2.2);
        d.draw(p.task?.data ? "data" : what === "web" ? "web" : what === "search" || (busy.has(id) && p.clip === "type") ? "write" : "rest", p.task?.data ? 4 + Math.floor((1.4 - p.flash) * 6) : what === "search" || what === "web" || busy.has(id) ? step + 4 : 0);
        d.material.color.setScalar((evening ? 0.9 : 0.75) * (1 + 0.9 * smooth(p.flash)));
      }
    }
    this.shine("room", evening ? 6 : 0, dt);
    // the light on the outbox: the answer left
    const lit = this.shine("out", story.lit ? 5 + 1.5 * Math.sin(Math.min(1, now.since / 3) * Math.PI) : 0, dt), out = this.anchors["lamp.out"] ?? this.anchors["mailbox.out"];
    if (out) shared.beacon.value.set(out.x - 0.03, out.y + 0.05, out.z, lit * (evening ? 0.012 : 0.03));
    this.ring(dt, story, hands, evening);
    this.ajar += ((now.at === "in" ? 1 : 0) - this.ajar) * Math.min(1, dt * 9);            // the letter that came holds its flap open
    this.turned("flap.in", axis.x, -1.15 * this.ajar);
    this.turned("flap.out", axis.x, now.at === "out" ? 1.1 * Math.sin(Math.PI * Math.min(1, now.since / 1.3)) : 0);

    // the letter goes from where it was to where it is, along a small arc
    const key = `${now.at}:${now.who}`;
    if (key !== this.held) { this.from.position.copy(letter.position); this.from.quaternion.copy(letter.quaternion); this.first = !letter.visible || this.held.startsWith("null"); this.long = now.at === "desk" ? 0.6 : now.at === "hand" && this.held.startsWith("hand") ? 0.2 : 0.42; this.held = key; }
    const shows = now.at || now.since < 0.5;
    letter.visible = !!shows && !(this.first && !now.at);
    if (!letter.visible) return;
    const spot = now.at === "desk" ? "letter." + now.who : now.at === "in" ? "mailbox.in" : now.at === "out" ? "mailbox.out" : now.at === "tray" ? "tray.owner" : null;
    if (now.at === "hand") { const hand = hands[now.who]; if (hand) { hand.updateWorldMatrix(true, false); hand.matrixWorld.decompose(a, b, c); } this.under(story.people[now.who], story.takes[now.who]); }
    else if (spot) {
      const slot = now.at === "in" || now.at === "out";
      a.copy(this.anchors[spot].at); b.copy(this.anchors[spot].quaternion).multiply(slot ? SLOT : FLAT);
      // out of the letterbox by its slot; into the outbox by the other
      if (slot) a.addScaledVector(this.anchors[spot].front, now.at === "in" ? -0.015 - 0.16 * (1 - smooth(now.since / 0.55)) : 0.1 - 0.23 * smooth((now.since - 0.4) / 0.6));
    }
    else { a.copy(this.from.position); b.copy(this.from.quaternion); }
    const t = Math.min(1, now.since / this.long);
    if (t < 1 && now.at && !this.first) { const e = smooth(t); const rise = Math.min(0.05, Math.abs(a.y - this.from.position.y)); a.lerpVectors(this.from.position, a, e); a.y += Math.sin(Math.PI * e) * rise; b.copy(this.from.quaternion.clone().slerp(b, e)); }
    letter.position.copy(a); letter.quaternion.copy(b); letter.scale.copy(ONE);
    const wide = now.at === "desk" && ["read", "write", "check"].includes(story.people[now.who].task?.what) ? 1 : 0;
    this.open += Math.max(-dt * 2.4, Math.min(dt * 2.4, wide - this.open));
    const o = smooth(this.open), solid = now.at ? (this.first ? Math.min(1, now.since / 0.2) : 1) : 1 - now.since / 0.5;
    letter.sheet.visible = o > 0.01;
    letter.sheet.position.set(-0.02 * o, 0.02 * o, 0.0005 + 0.004 * o); letter.sheet.scale.set(0.9 + 0.1 * o, 0.3 + 0.7 * o, 1);
    letter.body.position.set(0.15 * o, -0.03 * o, 0); letter.flap.position.copy(letter.body.position);
    letter.body.rotation.z = letter.flap.rotation.z = -0.22 * o;
    for (const m of [letter.body.material, letter.flap.material]) { m.opacity = solid; m.emissiveIntensity = evening ? 0.22 : 0.06; }
    letter.sheet.material.opacity = solid * Math.min(1, o * 3);
  }
  /** Who sits down or gets up leans on the desk with both hands: the letter in the hand (a, b) lies under them then, half on the keyboard. */
  under({ id, clip, since }, { sit_down, stand_up }) {
    const lies = clip === "sit_down" ? smooth(since / sit_down / 0.4) : clip === "stand_up" ? 1 - smooth((since / stand_up - 0.5) / 0.3) : 0, spot = this.anchors["letter." + id];
    if (!lies || !spot) return;
    a.lerp(c.set(-0.27, 0.017, -0.06).applyAxisAngle(axis.y, this.anchors["seat." + id].turn).add(spot.at), lies);
    b.slerp(this.lying.copy(spot.quaternion).multiply(FLAT).multiply(LEANT), lies);
  }
  /** A telephone blinks, then shines while somebody is on it. Those who have the gesture take the handset to their ear. */
  ring(dt, { call, takes }, hands, evening) {
    for (const [id, p] of Object.entries(this.phones)) {
      const mine = call.who === id, beat = call.since % 1.7, rings = mine && call.at === "ring" && (beat < 0.45 || (beat > 0.7 && beat < 1.15)), on = this.shine("phone." + id, mine && (rings || call.at === "talk") ? 4 : 0, dt * 3);
      p.light.material.emissive.set(0xff8420);
      if (mine) shared.beacon.value.set(p.phone.position.x, p.phone.position.y + 0.14, p.phone.position.z, on * (evening ? 0.003 : 0.006));
      p.up = Math.max(0, Math.min(1, p.up + (mine && call.off && takes[id].call_up ? dt : -dt) / 0.25));
      p.handset.position.copy(p.rest.position); p.handset.quaternion.copy(p.rest.quaternion);
      if (rings) p.handset.position.y += 0.0012 * Math.sin(call.since * 90);
      if (!p.up) continue;
      const e = smooth(p.up);
      hands[id].updateWorldMatrix(true, false); hands[id].matrixWorld.decompose(a, b, c);
      b.premultiply(p.phone.quaternion.clone().invert()).multiply(HELD); p.phone.worldToLocal(a).add(c.set(0, -0.022, 0).applyQuaternion(b));
      p.handset.position.lerp(a, e); p.handset.quaternion.slerp(b, e);
    }
  }
  /** Lights a lamp, or puts it out, in a quarter of a second; how bright it is now. */
  shine(name, bright, dt) {
    const lamp = this.lamps[name];
    if (!lamp) return bright;
    for (const m of lamp) { m.userData.on = (m.userData.on ?? 0) + (bright - (m.userData.on ?? 0)) * Math.min(1, dt * 4); m.emissive.set(0xffc98a); m.emissiveIntensity = m.userData.on; }
    this.halos[name].material.opacity = lamp[0].userData.on * 0.1; this.halos[name].visible = lamp[0].userData.on > 0.02;
    return lamp[0].userData.on;
  }
  close() {
    this.scene.traverse((o) => { if (o.isMesh) { o.geometry.dispose(); o.material.map?.dispose(); o.material.dispose(); } });
    Object.values(this.pictures).forEach((t) => { t.dispose(); t.image?.close?.(); });
  }
}
export { smooth };
