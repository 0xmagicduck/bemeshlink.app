// A person and the bird: clips laid over one another by the story, then what a clip cannot know (where they look, blinking,
// breathing, a nod).
import { AdditiveBlending, AnimationMixer, BackSide, BufferAttribute, BufferGeometry, Color, DoubleSide, FrontSide, LoopOnce, MeshPhysicalMaterial, MeshStandardMaterial, Quaternion, Vector3 } from "three";
import { maps } from "./load.js";
import { lit, named, smooth } from "./room.js";
import { AGENTS } from "./story.js";

const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a)), clamp = (v, m) => Math.max(-m, Math.min(m, v));
const UP = new Vector3(0, 1, 0), v = new Vector3(), w = new Vector3(), q = new Quaternion(), k = new Quaternion();

// ---------------------------------------------------------------- the light on people
/** What people_light.py measured in the room: places (x, z), then for day and night, place, height (0.9 and 1.4 m) and side (+x -x +y -y +z -z) the light that
    falls there, divided by pi: a byte is the square root of a quarter of it. The direct sun is not in it, the lamps are. */
const AT = [-2.98,0.41,-2.47,-0.11,-1.76,0.48,0.04,0.81,-0.57,0.43,-1.13,0.93,3.03,0.41,2.52,-0.11,1.81,0.48,-1.54,-1.99,-0.8,-2.51,-0.35,-1.7,1.59,-1.99,0.85,-2.51,0.4,-1.7,-4.25,-1.5,4.25,-1.5,-3.55,-2.62,-4.1,-0.72,-1.95,-0.5,0.0,-0.6,1.95,-0.5,4.1,-0.72,-4.1,1.9,-1.5,0.95,1.55,0.95,4.1,1.9,-1.5,2.3,1.55,2.3,-0.25,-1.75,0.35,-1.75], LIGHT = Uint8Array.from(atob("cGlmMy8sV1RUNCskaWNhLi80fHd0PTc1V1RTPjQseHRzODc7dnFvOzY1YV9hOC4meHNwOTg+jYmGPTk3Yl9fPjQrhYF/OjpAaWNgSkRAXVpbRzoue3Z1Ojk+ioaDSkRAaWVkSTwxiYWDPTtAU0tHUElGVVFRRTgtd3FvMC4xVU9LU05MVE9ORzsxe3h3RUJGUktITUhGU1BSSTsvdXBuQ0FGcm1qTUhGZGBfSDswhIB+RUJGW1RQT0lHWlZXUUEzenZ2QT5BeXRxT0pHZmJgTD80h4SDQT5BPjYwVVFQTUlKPjQqaWJfMzQ6Rj45WlVUTEhHSj81cGxqSUdLR0A7U05NUU5RQDQqamVjSUhOS0M+VE9OTEhJSTwyb2pnSklPU0pEWFJQVFFSUEEzeXNxRkRJUktGV1JQUUxLU0U5eHRySEZKSURFMzE1T1BaJyAcTkpINThBTkpLPTxBVFZhLygiX1tZSUxYSENEP0BIVVhlNSskV1BNTFBeSURFQ0RMUlZkOzAoW1ZTUFNgTUZEQ0FHVldhSTouYFpXTVBcS0VERkVLVVZgQzYsY11aT1JeQTw5SklPUFFcNi0mU0xJOj5JS0ZFTk1SVFZhPjQtXlhVTlFcQT4/S0tSVFZiPjIpWlNQS05aRkJDTExTUlViQTYtX1lVTU9aSEJBTElMVldhSzsuYltYTU9aSURES0lOVVZgRzovY11aUFJeZ2RjOTEvVlNVLygjYV1cOTc5bGppOjIxUlFULyciZmNhPDs/WlFJUU9UV1ZdWE1CXFVQUVFZVk5HU1JWWVddT0Q7XldTUlNcTkxLMS4uTUxRJR4aW1hWLCkpU1BQNjU2T09WKCIeX1xaNTQ0amdmNC4rVFJULiYhYV5dOjc7c3BuNzIvUE1PMCgjaWVkOjg8bmpoPzo5Y2FjNSsjeHRyOTg+ioaEQDw8ZmRlOjAoiYWDPT5HT0dDSUZHU1FWSzwvZmFfT01VTkhFSUZHTUtPSTswbWhmTExUSUI+UUxNUU5SPjIoaWRiQ0JKTEVBUk1OTElMRjovbGdkSkpSUkhAU05QU1FVV0g7WVNQV1VaUUhAVVFTTUpNUkU6XlhVVFJYW1dWQTs4V1NTOC8pcG5vNzIxX1taQTs4U09NPTUvdXNzOTQzYFpWTkhFXFhZT0Aze3d3QT5BenRxTUhFY19eSz4zhYKBQT5AVExIWlRSWFVVVkY3enZ1SkVIVE1JWlRSVVBPU0Q4fHh4SUVHRz86YVxbWFRVSz4ycW9xRj89RD05Y19eU09OS0A3dnR0RD49ZF9dWVRUa2hpSDsxioiKRkA+Z2JgXFhWZmJiTEE4kY+RRD48WlVTZGBfbGlqTkA0iYiKTkZEXllWZ2JhZ2NiUEQ6kY+RS0RBS0RDRkRKVVdhSjsvYltYTVBcS0VFR0dMVVdhQzcsY11ZT1JeTEZFS0lOVldhTDwvZV5aTlBcSENDS0pPVVZgSDswY11aUFNebmBSRj01mId0LiQchHhsSEA6g3NiMiomuKOKPTMtnI19T0Y/al1QRDs0hHVlNykdbmJXVkxEdGZXUUc9hndmOCsii3xsYVZNaVxPZllMh3hnOisfW1FIXFFIcWNVf3BghndlOy0ial5TZVlOcWFRXFNMnox3LyUdiHlrQzs0XVFFYFdOuaSLPDIslod3X1RKbWBSXlFFh3hoOiwfa2FZYVVLe21dZllMhnZlPDAngHNnaFtQcWRXYVRIhHVlOCoeR0A+W09Gh3dnbWBSgXJhOi4kUkpFX1RJV0xAa15Rn414KiIblIV1RT44LykmgnJit6OKNzAsm4x8T0ZARj43alxPhHVlNigdb2RZVkxGUEc/cmRVhXZmNiohi3xsYVdOaVxQaVxPh3hnOywfW1FJXFFIfnBgcGNVhnZlOy0jal9TZVlOhXRiOzc2m4t6KiEalYd3KyouZltSPDg3t6SPODEuqpqHLi00WE5HUkpDc2lhNSkeh3hnNTI4WVBKYVhPbmReNCkhjH1sLy42ZFhOaV5TgHNnOSofZ1tPNTE2bWFVhXZngHNnOSwhb2JVMS41Pjs7gnFfm4t6Jh8alYZ2KSgtQj4+ZVlOt6SPNzAtqpmGMzE2WE9JU0lCdWlgNikfinpoOzU3ZlxUVUxFbmRdNywkjX1sNDA0bWFWYVZMgHNnOCkeZ1tPODM2iHlqa19TgXNnOiwib2JVNDA2YFVLMCUgSUA8LiQbS0I6KiUlY1hOLyUgQDk4LiMbTkQ7KycoNi0mYFVLS0M/NSsiS0I6NzExNS0mYldNQDk3MiggTUQ7OjU0WlBHKCIeRkA9KB4WV0xCJyEdXVNKKSQiPjk6KSAZWU5ELCckal1SMCYgU0lCMCQbUkhAODAucGNWMCcgSkE7MCUdWU5EOTIwbV9SST83hndnOiseZ1tQX1RKfG5eUkg+iXloNyofdGdZfXBiZVlNY1dLfnFjPy4haVxRXFJMcGJVcGJUdmlbPC4ibmJVaV5VTEI6a11QhnhoOiseZ1tQYFVMU0pAemxcinppNikfc2ZYgHJkLSUfaV1RU0pCMiYdUEc/PTY0LiYgbmFUSUE6MicfV01EPDY0ZVlNNi0mWU9FMCQcLiotVUo/c2VXNSwlU0lAMCUdLSksYVVIa15RZ1pNhHVkOCoePjc1Wk5FeWpbe2xcgHFhOCsgRDw4XlJIaFtObF9ShHVlOisfPzg2WU1EemxdeWtcgHFhOiwiRD05XlJIMCciX1RJVk1ELCIaLCgrT0U8LychcmVXUklALSMcKycqYVVJYFVKTEI6aF1TNCcdLiwxcGJUaVxQVEpAYVZMMiYdLSsxe2xcTEM7YFRKaF1TNCcdLSsxcGNVVEpAaVxQYFVLMyceLSswfG1cZFhOZltQfHBlOSsfZ1tONzI2bmJXf3Fie29kOSwhcWNVMS41Z1xTYFVLfnFmOSofZlpONzI2gnRmal5SfXBlOi0icGNVMzA1"), (c) => c.charCodeAt(0)), SIDES = 12, HOURS = 2;
const PLACES = AT.length / 2;

/** The light around a point of the floor, between the places where it was measured: HOURS x 2 heights x 6 sides. */
export function around(x, z, out) {
  let all = 0;
  out.fill(0);
  for (let i = 0; i < PLACES; i++) {
    const w = 1 / ((x - AT[2 * i]) ** 2 + (z - AT[2 * i + 1]) ** 2 + 0.02) ** 2;
    all += w;
    for (let h = 0; h < HOURS; h++) for (let k = 0; k < SIDES * 3; k++) out[h * SIDES * 3 + k] += w * (LIGHT[(h * PLACES + i) * SIDES * 3 + k] / 255) ** 2 * 4;
  }
  for (let k = 0; k < out.length; k++) out[k] /= all;
  return out;
}

const PARS = /* glsl */`uniform vec4 desk; uniform vec3 around[ 24 ]; uniform int screen;
bool dusk() { return pointLights[ 0 ].color.r > 0.0; }      // the desk lamps are lit: their light is in what was measured
vec3 reaches( vec3 n, float high ) {
	vec3 k = n * n; ivec3 s = ivec3( n.x < 0.0 ? 1 : 0, n.y < 0.0 ? 3 : 2, n.z < 0.0 ? 5 : 4 ) + ( dusk() ? 12 : 0 );
	return PI * ( k.x * mix( around[ s.x ], around[ s.x + 6 ], high ) + k.y * mix( around[ s.y ], around[ s.y + 6 ], high ) + k.z * mix( around[ s.z ], around[ s.z + 6 ], high ) );
}
float lum( vec3 c ) { return dot( c, vec3( 0.2126, 0.7152, 0.0722 ) ); }
// their own screen, near enough to be seen on a face; the lights are the five lamps, then the five screens
vec3 glows( vec3 n ) { vec3 ray = pointLights[ screen ].position + vViewPosition; float far = length( ray ); return pointLights[ screen ].color * getDistanceAttenuation( far, pointLights[ screen ].distance, pointLights[ screen ].decay ) * saturate( dot( n, ray / far ) * 0.8 + 0.2 ) * 1.6; }
`;
// Everything the materials share: where the point is, what shades it, how strong the sun or the lamps overhead are.
const HERE = /* glsl */`
vec3 eyeward = normalize( vViewPosition ), place = ( ( vec4( - vViewPosition, 1.0 ) - viewMatrix[ 3 ] ) * viewMatrix ).xyz;
vec3 facing = transformNormalByInverseViewMatrix( normal, viewMatrix ), broad = transformNormalByInverseViewMatrix( nonPerturbedNormal, viewMatrix );
float high = smoothstep( 0.9, 1.4, place.y ), evening = dusk() ? 1.0 : 0.0, own = 1.0, seen = 1.0;
#if defined( USE_SHADOWMAP ) && NUM_DIR_LIGHT_SHADOWS > 1
	DirectionalLightShadow falls = directionalLightShadows[ 0 ], through = directionalLightShadows[ 1 ];
	own = getShadow( directionalShadowMap[ 0 ], falls.shadowMapSize, 1.0, falls.shadowBias, falls.shadowRadius, vDirectionalShadowCoord[ 0 ] );
	seen = getShadow( directionalShadowMap[ 1 ], through.shadowMapSize, 1.0, through.shadowBias, through.shadowRadius, vDirectionalShadowCoord[ 1 ] );
#endif
float under = 1.0 - desk.w * smoothstep( 0.8, 0.62, place.y ) * smoothstep( 0.0, 0.3, dot( place.xz - desk.xy, vec2( sin( desk.z ), cos( desk.z ) ) ) );
float low = mix( 0.55, 1.0, smoothstep( 0.0, 0.8, place.y ) ) * mix( 0.45, 1.0, under );
vec3 towards = directionalLights[ 0 ].direction, sun = directionalLights[ 0 ].color * mix( 0.12, 1.0, under ) * seen * ( 1.0 - evening );
// in the evening the lamps overhead are in the measured light: a shadow takes them out of it
float lampless = 1.0 - evening * 0.62 * ( 1.0 - own ) * saturate( facing.y * 0.5 + 0.65 );
vec3 lamp = evening * own * reaches( vec3( 0.0, 1.0, 0.0 ), high );
`;
const MIRROR = /* glsl */`
// the picture of the room was taken in its middle: it is as bright here as the light measured here says
vec3 back = transformDirectionByInverseViewMatrix( reflect( - eyeward, normal ), viewMatrix );
float fit = min( 2.0, lum( reaches( back, high ) ) / max( 0.01, lum( PI * textureLod( envMap, back, ENVMAP_MAX_LOD ).rgb * envMapIntensity ) ) );
`;
const SKIN = HERE + MIRROR + /* glsl */`
float open = texelRoughness.r, thin = texelRoughness.b, facingEye = saturate( dot( normal, eyeward ) );
vec3 kept = computeMultiBounceOcclusion( open, material.diffuseContribution );
// light goes in and comes out a little further on: red the furthest, so the relief shows less in it and it passes the edge of a shadow
vec3 around_ = vec3( reaches( normalize( mix( facing, broad, 0.85 ) ), high ).r, reaches( normalize( mix( facing, broad, 0.5 ) ), high ).g, reaches( normalize( mix( facing, broad, 0.3 ) ), high ).b ) * low * lampless;
vec3 wrap = vec3( 0.16, 0.1, 0.08 ) + thin * vec3( 0.2, 0.05, 0.03 ), slant = vec3( dot( mix( normal, nonPerturbedNormal, 0.85 ), towards ), dot( mix( normal, nonPerturbedNormal, 0.5 ), towards ), dot( mix( normal, nonPerturbedNormal, 0.3 ), towards ) );
vec3 edge = pow( vec3( own ), vec3( 0.9, 0.98, 1.0 ) );
reflectedLight.directDiffuse += sun * edge * saturate( ( slant + wrap ) / ( ( 1.0 + wrap ) * ( 1.0 + wrap ) ) ) * mix( 1.0, open, 0.35 ) * RECIPROCAL_PI * material.diffuseContribution;
reflectedLight.indirectDiffuse += ( around_ + glows( mix( normal, nonPerturbedNormal, 0.4 ) ) ) * kept * RECIPROCAL_PI * material.diffuseContribution;
float shut = computeSpecularOcclusion( facingEye, open * open, material.roughness );
PhysicalMaterial oily = material; oily.roughness = max( 0.24, material.roughness * 0.62 );
vec3 gleam = BRDF_GGX( towards, eyeward, normal, material ) * 0.75 + BRDF_GGX( towards, eyeward, normal, oily ) * 0.25;
reflectedLight.directSpecular += ( sun * own + lamp * 0.8 ) * saturate( dot( normal, towards ) ) * gleam * shut;
reflectedLight.indirectSpecular += ( getIBLRadiance( eyeward, normal, material.roughness ) * 0.75 + getIBLRadiance( eyeward, normal, oily.roughness ) * 0.25 ) * fit * low * lampless * shut * EnvironmentBRDF( normal, eyeward, material.specularColor, material.specularF90, material.roughness );
`;
const CLOTH = /* glsl */`
normal *= faceDirection;      // a fold turned inside out under an arm is lit as the cloth around it
` + HERE + MIRROR + /* glsl */`
vec3 falls_ = reaches( facing, high ) * low * lampless + glows( normal ) * under;
float rim = pow( 1.0 - saturate( dot( normal, eyeward ) ), 4.0 );
reflectedLight.directDiffuse += sun * own * saturate( ( dot( normal, towards ) + 0.12 ) / 1.2544 ) * RECIPROCAL_PI * material.diffuseContribution;
reflectedLight.indirectDiffuse += falls_ * RECIPROCAL_PI * ( material.diffuseContribution + 0.035 * rim * material.roughness );
// against the light, threads shade one another: the sun leaves no white streak on them
reflectedLight.directSpecular += ( sun * own * 0.25 + lamp * 0.6 ) * saturate( dot( normal, towards ) ) * BRDF_GGX( towards, eyeward, normal, material );
reflectedLight.indirectSpecular += getIBLRadiance( eyeward, normal, material.roughness ) * fit * low * lampless * 0.6 * EnvironmentBRDF( normal, eyeward, material.specularColor, material.specularF90, material.roughness );
`;
const EYE = HERE + MIRROR + /* glsl */`
PhysicalMaterial wet = material; wet.roughness = 0.07; wet.specularColor = vec3( 0.03 );
reflectedLight.directDiffuse += sun * own * saturate( dot( normal, towards ) * 0.7 + 0.2 ) * RECIPROCAL_PI * material.diffuseContribution;
reflectedLight.indirectDiffuse += reaches( normalize( facing + vec3( 0.0, 0.25, 0.0 ) ), high ) * low * lampless * vColor.r * RECIPROCAL_PI * material.diffuseContribution;
reflectedLight.directSpecular += ( sun * own + lamp * 0.5 ) * saturate( dot( normal, towards ) ) * BRDF_GGX( towards, eyeward, normal, wet );
reflectedLight.indirectSpecular += getIBLRadiance( eyeward, normal, wet.roughness ) * fit * low * vColor.r * 0.5 * EnvironmentBRDF( normal, eyeward, wet.specularColor, 1.0, wet.roughness );
`;
const HAIR = /* glsl */`
normal *= faceDirection;      // both sides of a lock are lit as the mass of hair it lies on
` + HERE + /* glsl */`
vec3 along = vWay / max( 1e-4, length( vWay ) );
own = mix( own, 1.0, 0.6 * lum( material.diffuseContribution ) );      // light goes through white hair: strands do not blacken one another
vec3 round_ = reaches( facing, high ), side = normalize( vec3( lum( reaches( vec3( 1.0, 0.0, 0.0 ), high ) - reaches( vec3( -1.0, 0.0, 0.0 ), high ) ), lum( reaches( vec3( 0.0, 1.0, 0.0 ), high ) - reaches( vec3( 0.0, -1.0, 0.0 ), high ) ), lum( reaches( vec3( 0.0, 0.0, 1.0 ), high ) - reaches( vec3( 0.0, 0.0, -1.0 ), high ) ) ) + 1e-4 );
float deep = vColor.g;
reflectedLight.directDiffuse += sun * own * ( saturate( dot( normal, towards ) * 0.75 + 0.25 ) + 0.5 * pow( saturate( dot( - eyeward, towards ) ), 6.0 ) ) * RECIPROCAL_PI * material.diffuseContribution;
reflectedLight.indirectDiffuse += round_ * low * lampless * RECIPROCAL_PI * material.diffuseContribution;
// a strand mirrors as a cylinder does: a white gleam nearer the tip, a second one through the strand, in its colour, nearer the root
float fibre = fract( sin( floor( vMapUv.x * 90.0 ) * 78.233 ) * 43758.5453 ) - 0.5;
vec3 first = normalize( along + normal * ( 0.09 + 0.3 * fibre ) ), second = normalize( along - normal * 0.14 ), from = normalize( ( viewMatrix * vec4( side, 0.0 ) ).xyz );
#define STRAND( t, l, p ) pow( max( 0.0, 1.0 - pow2( dot( t, normalize( l + eyeward ) ) ) ), p )
#define LOBES( l, a, b ) ( vec3( 0.03 ) * STRAND( first, l, a ) + material.diffuseContribution * 0.35 * STRAND( second, l, b ) ) * saturate( dot( normal, l ) * 1.4 + 0.15 )
reflectedLight.directSpecular += ( ( sun * own + lamp * 0.35 ) * LOBES( towards, 160.0, 36.0 ) + reaches( side, high ) * low * lampless * 0.8 * LOBES( from, 30.0, 9.0 ) ) * deep * deep * ( 0.9 + fibre ) * step( 0.01, dot( vWay, vWay ) );
`;
// a lock covers as many of the pixel's samples as it is opaque, a little more or less from one pixel to the next: tips fade, plates have no edge
const SOFT = /* glsl */`
#ifdef ALPHA_TO_COVERAGE
	diffuseColor.a = saturate( diffuseColor.a * 1.25 + 0.25 * ( fract( 52.9829189 * fract( dot( gl_FragCoord.xy, vec2( 0.06711056, 0.00583715 ) ) ) + vColor.r * 9.0 ) - 0.5 ) );
	if ( diffuseColor.a < 0.06 ) discard;
#else
	if ( diffuseColor.a < 0.45 ) discard;
#endif
`;
const HOW = { skin: SKIN, cloth: CLOTH, eye: EYE, hair: HAIR };
/** One person's light on one of their materials. */
function worn(material, how, { desk, light, screen }) {
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, { desk, around: light, screen });
    if (how === "hair") {                                    // which way each strand goes, for its gleam: lashes and shells have none
      shader.vertexShader = shader.vertexShader.replace("void main() {", "attribute vec3 way; varying vec3 vWay;\nvoid main() {").replace("#include <skinnormal_vertex>", "#include <skinnormal_vertex>\nvWay = normalMatrix * ( skinMatrix * vec4( way, 0.0 ) ).xyz;");
    }
    shader.fragmentShader = shader.fragmentShader.replace("void main() {", (how === "hair" ? "varying vec3 vWay;\n" : "") + PARS + "void main() {").replace("#include <lights_fragment_begin>", HOW[how]).replace("#include <lights_fragment_maps>", "").replace("#include <lights_fragment_end>", "").replace("#include <aomap_fragment>", "")
      .replace("#include <alphatest_fragment>", how === "hair" ? SOFT : "#include <alphatest_fragment>");
  };
  material.customProgramCacheKey = () => "worn " + how;
  return material;
}
/** The same light on a thing of somebody's desk that goes to their ear: it keeps its colour next to the hand and the face. */
export const carried = (material, id, { x, z }) => worn(material, "cloth", { desk: { value: { x, y: z, z: 0, w: 0 } }, light: { value: around(x, z, new Float32Array(HOURS * SIDES * 3)) }, screen: { value: AGENTS.length + AGENTS.indexOf(id) } });

/** Hair is kept as lines, a tenth of the bytes: here each line becomes a ribbon that carries one lock of the picture. The colour of a point says how much
    light is left there, the tint of the lock, its width and which lock it is. */
function ribbons({ geometry: from, userData: { strands, locks, wide } }) {
  const points = from.attributes.position.count, to = new BufferGeometry(), index = [];
  const twice = (a, size = a.itemSize) => { const all = new Float32Array(points * 2 * size); for (let i = 0; i < points; i++) for (let k = 0; k < size; k++) all[i * 2 * size + k] = all[(i * 2 + 1) * size + k] = a.getComponent(i, k); return all; };
  const position = twice(from.attributes.position), normal = twice(from.attributes.normal), said = from.attributes.color, uv = new Float32Array(points * 4), color = new Float32Array(points * 6), way = new Float32Array(points * 6), along = new Vector3(), out = new Vector3(), side = new Vector3();
  let i = 0, turn = 1;
  for (const [count, long] of strands) for (let n = 0; n < count; n++) {
    const [left, right, tip, root] = locks[Math.round(said.getW(i) * 15)], tint = said.getY(i) * 2 - 1;
    turn = (turn * 48271) % 2147483647;
    const roll = (turn / 2147483647 - 0.5) * 0.5, flip = turn % 2;
    for (let k = 0; k < long; k++, i++) {
      const s = (k / (long - 1)) ** (long > 4 ? 1.7 : 1.2), a = Math.max(k - 1, 0) - k + i, b = Math.min(k + 1, long - 1) - k + i;
      along.fromBufferAttribute(from.attributes.position, b).sub(v.fromBufferAttribute(from.attributes.position, a)).normalize();
      out.fromArray(normal, i * 6); side.crossVectors(out, along).normalize(); v.copy(side); side.applyAxisAngle(along, roll);
      const half = said.getZ(i) * wide * 0.5 * smooth(long > 4 ? (s + 0.04) / 0.2 : (s + 0.15) / 0.27) * (1 - 0.5 * smooth((s - 0.55) / 0.45)), light = 0.25 + 0.75 * said.getX(i);
      for (const e of [0, 1]) {
        const at = (i * 2 + e) * 3, to_ = e ? 1 : -1;
        for (const [d, axis] of ["x", "y", "z"].entries()) { position[at + d] += side[axis] * half * to_; normal[at + d] = out[axis] + v[axis] * 0.35 * to_; way[at + d] = along[axis]; }
        uv.set([(e === flip) ? left : right, root + (tip - root) * s], (i * 2 + e) * 2);
        color.set([light * (1 + 0.42 * tint), light * (1 + 0.36 * tint), light * (1 + 0.28 * tint)], at);
      }
      if (k) index.push(i * 2 - 2, i * 2 - 1, i * 2 + 1, i * 2 - 2, i * 2 + 1, i * 2);
    }
  }
  for (const [name, values, size] of [["position", position, 3], ["normal", normal, 3], ["uv", uv, 2], ["color", color, 3], ["way", way, 3], ["skinWeight", twice(from.attributes.skinWeight), 4]]) to.setAttribute(name, new BufferAttribute(values, size));
  to.setAttribute("skinIndex", new BufferAttribute(Uint8Array.from(twice(from.attributes.skinIndex)), 4));
  for (const [name, list] of Object.entries(from.morphAttributes)) to.morphAttributes[name] = list.map((a) => new BufferAttribute(twice(a), 3));
  to.morphTargetsRelative = from.morphTargetsRelative;
  to.setIndex(index);
  from.dispose();
  return to;
}

export class Person {
  constructor(id, gltf, pictures) {
    Object.assign(this, { id, root: gltf.scene, pictures, clips: {}, bones: {}, faces: [], weight: {}, face: { yaw: 0, pitch: 0, eyeX: 0, eyeY: 0, smile: 0, jaw: 0, blink: 0, brow: 0, frown: 0 }, mood: { smile: 0, brow: 0, frown: 0, lids: 0 }, dart: [0, 0] });
    this.seed = id.charCodeAt(0) + id.length * 7;
    this.desk = { value: { x: 0, y: 0, z: 0, w: 1 } };       // seat x, seat z, turn, how much one sits at it
    this.screen = { value: AGENTS.length + AGENTS.indexOf(id) };
    this.light = { value: new Float32Array(HOURS * SIDES * 3) }; this.lightAt = [99, 99];
    this.nextBlink = 1 + this.random() * 3; this.nextLook = this.nextStop = this.nextMood = 0; this.wander = null; this.time = this.random() * 60;
    this.root.traverse((o) => { if (o.isBone || !o.isMesh) this.bones[named(o)] ??= o; });
    this.root.traverse((o) => { if (o.isMesh) this.dress(o); });
    this.mixer = new AnimationMixer(this.root);
    for (const clip of gltf.animations) { const action = this.mixer.clipAction(clip); action.weight = 0; this.clips[clip.name] = action; }
    this.stride = this.clips.walk?.getClip().userData?.speed ?? 1.25;
    this.hold = this.bones.hold || this.bones.hand_r;
    this.root.updateMatrixWorld(true);
    this.rest = this.bones.head ? this.bones.head.getWorldQuaternion(new Quaternion()).invert() : null;      // from the head's bone to "facing +z"
    this.leans = ["spine_03", "neck_01", "head"].filter((name) => this.bones[name]).map((name) => [this.bones[name], this.bones[name].quaternion.clone()]);
    this.eyes = new Vector3(); this.clip = ""; this.pose = {};
  }
  random() { this.seed = (this.seed * 48271) % 2147483647; return this.seed / 2147483647; }
  dress(o) {
    if (o.userData.strands) o.geometry = ribbons(o);
    const old = o.material, part = old.name, { map = null, normalMap = null, roughnessMap = null } = maps(old, this.pictures);
    const common = { name: part, map, normalMap, normalScale: old.normalScale.clone(), roughnessMap, color: map ? new Color(0xffffff) : old.color, vertexColors: old.vertexColors };
    o.castShadow = o.receiveShadow = true; o.frustumCulled = false;
    if (/body/.test(part)) o.material = worn(new MeshPhysicalMaterial({ ...common, roughness: 1, specularIntensity: 0.62 }), "skin", this);
    else if (/eye/.test(part)) { o.material = worn(new MeshStandardMaterial({ ...common, roughness: 0.5, alphaTest: 0.5, side: FrontSide }), "eye", this); o.castShadow = false; }
    else if (/hair/.test(part)) o.material = worn(new MeshStandardMaterial({ ...common, roughness: 0.6, alphaTest: 0.32, alphaToCoverage: true, side: DoubleSide }), "hair", this);
    else if (/glass/.test(part)) { o.material = new MeshPhysicalMaterial({ name: part, color: 0x000000, roughness: 0.06, specularIntensity: 0.45, transparent: true, blending: AdditiveBlending, depthWrite: false }); o.castShadow = o.receiveShadow = false; }
    else o.material = worn(new MeshStandardMaterial({ ...common, roughness: roughnessMap ? 1 : old.roughness, side: DoubleSide, shadowSide: BackSide }), "cloth", this);
    old.dispose();
    if (o.morphTargetDictionary) this.faces.push(o);
  }
  /** How long this person's gestures last, for the story: somebody in a hurry walks a little faster than the clip. */
  life() {
    const clip = (name) => this.clips[name]?.getClip(), out = {};
    for (const name of ["stand_up", "sit_down", "pick", "give"]) if (clip(name)) out[name] = clip(name).duration;
    const at = (name, key, as) => { const s = clip(name)?.userData?.[key]; if (s) out[as] = s; };
    at("stand_up", "clear", "clear"); at("pick", "contact", "picked"); at("give", "contact", "given");
    return { ...out, walk: Math.min(1.25, Math.max(0.95, this.stride * 1.15)) };
  }
  /** Which clips are seen, and how much of each. */
  blend(dt, p, clip) {
    const { clips } = this;
    if (clip !== this.clip) {
      this.clip = clip;
      const action = clips[clip];
      if (p.once && p.clip === clip) { action.reset(); action.setLoop(LoopOnce, 1); action.clampWhenFinished = true; }
      else if (!action.isRunning()) action.time = this.random() * action.getClip().duration;
      action.enabled = true; action.play();
    }
    const walks = clip === "walk" || clip === "walk_carry", step = walks ? smooth(p.speed / 0.55) : 0, quick = dt / (walks ? 0.22 : p.once ? 0.2 : 0.4);
    const target = walks ? { [clip]: step, [clip === "walk" ? "idle" : "read_stand"]: 1 - step } : { [clip]: 1 };
    let sum = 0;
    for (const [name, action] of Object.entries(clips)) {
      const goal = target[name] ?? 0, now = this.weight[name] ?? 0, next = now + clamp(goal - now, quick);
      if (next > 0 && !action.isRunning() && !action.paused) action.play();
      this.weight[name] = next; sum += next;
      if (!next && now) action.stop();
    }
    for (const [name, action] of Object.entries(clips)) if (this.weight[name]) { action.enabled = true; action.setEffectiveWeight(this.weight[name] / sum); }
    if (walks) clips[clip].timeScale = Math.max(0.2, p.speed / this.stride);
  }
  /** dt: seconds of the story; real: seconds of the clock, for what does not hurry (blinking, breathing). */
  update(dt, real, p, { point, busy, still, target }) {
    this.time += real;
    const { bones, face, root } = this;
    root.position.set(p.x, 0, p.z); root.rotation.y = p.turn;
    let clip = p.clip;
    if (p.task?.what === "check") clip = Math.floor(p.since / 3.4) % 3 === 1 ? "write" : "read_sit";      // she reads, marks, reads on
    else if (clip === "sit" && busy && !p.up) clip = Math.floor(this.time / 11 + this.seed % 5) % 4 ? "type" : "sit";
    else if (clip === "idle" && p.talk > 0) clip = "talk";
    if (!this.clips[clip]) clip = p.up ? "idle" : "sit";
    this.blend(still ? 9 : dt, p, clip);
    for (const [bone, clips] of this.leans) bone.quaternion.copy(clips);       // the mixer leaves alone what did not move since the last picture
    this.mixer.update(dt);
    for (const [bone, clips] of this.leans) clips.copy(bone.quaternion);
    const seated = p.up ? 0 : 1;
    Object.assign(this.desk.value, { x: target.x, y: target.z, z: target.turn }); this.desk.value.w += (seated - this.desk.value.w) * Math.min(1, dt * 3);
    if (Math.hypot(p.x - this.lightAt[0], p.z - this.lightAt[1]) > 0.02) { this.lightAt = [p.x, p.z]; around(p.x, p.z, this.light.value); }
    if (!bones.head) return;

    // breathing, then the head and the eyes towards what counts
    root.updateMatrixWorld(true);
    const breath = Math.sin(this.time * 1.55) * 0.011;
    if (bones.spine_03) this.lean(bones.spine_03, w.set(Math.cos(p.turn), 0, -Math.sin(p.turn)), breath);
    bones.head.getWorldPosition(this.eyes); this.eyes.y += 0.06;
    if (this.time > this.nextLook) { this.nextLook = this.time + 1.6 + this.random() * 4.2; this.wander = this.random(); this.nextStop = 0; if (this.random() < 0.35) this.nextBlink = Math.min(this.nextBlink, this.time); }
    if (this.time > this.nextStop) { this.nextStop = this.time + 0.35 + this.random() ** 2 * 1.8; this.dart = [(this.random() - 0.5) * 0.14, (this.random() - 0.5) * 0.1]; }      // eyes stop here and there on what they look at
    const aim = point(this, p), free = clip.startsWith("call") ? 0.15 : 1;      // the handset stays at the ear
    v.copy(aim).sub(this.eyes);
    const yaw = wrap(Math.atan2(v.x, v.z) - p.turn), pitch = Math.atan2(v.y, Math.hypot(v.x, v.z)), behind = Math.abs(yaw) > 1.9 ? 0 : 1;
    w.set(0, 0, 1).applyQuaternion(bones.head.getWorldQuaternion(q).multiply(this.rest));                   // where the clip has the face
    const nowYaw = wrap(Math.atan2(w.x, w.z) - p.turn), nowPitch = Math.asin(clamp(w.y, 1));
    const wantYaw = (clamp(yaw * 0.72 * behind, 1.05) - nowYaw) * free, wantPitch = (clamp(pitch * 0.68, 0.6) - nowPitch) * free + (p.nod > 0 ? -0.2 * Math.sin((1.1 - p.nod) * 11.4) * Math.min(1, p.nod * 3) : 0);
    const ease = still ? 1 : 1 - Math.exp(-real * 4.2);
    face.yaw += (clamp(wantYaw, 1.1) - face.yaw) * ease; face.pitch += (clamp(wantPitch, 0.55) - face.pitch) * (p.nod > 0 ? 1 - Math.exp(-real * 16) : ease);
    for (const [bone, share] of [[bones.neck_01, 0.38], [bones.head, 0.62]]) if (bone) {
      this.lean(bone, UP, face.yaw * share);
      const side = p.turn + nowYaw + face.yaw;
      this.lean(bone, w.set(Math.cos(side), 0, -Math.sin(side)), -face.pitch * share);
    }
    const quick = still ? 1 : 1 - Math.exp(-real * 26);
    face.eyeX += (clamp((yaw - nowYaw - face.yaw) * 1.7 * behind + this.dart[0], 1) - face.eyeX) * quick;
    face.eyeY += (clamp((pitch - nowPitch - face.pitch) * 1.9 + this.dart[1], 1) - face.eyeY) * quick;

    // the face
    if (this.time > this.nextBlink + 0.19) this.nextBlink = this.time + (this.random() < 0.15 ? 0.12 : 1.8 + this.random() * 4.5);
    const shut = still ? 0 : Math.max(0, 1 - Math.abs(this.time - this.nextBlink - 0.085) / 0.085);
    if (this.time > this.nextMood) { this.nextMood = this.time + 1.5 + this.random() * 5; this.mood = { smile: this.random() ** 2 * 0.3, brow: this.random() ** 3 * 0.6, frown: this.random() ** 3 * 0.3, lids: this.random() * 0.12 }; }
    const { mood } = this, met = typeof p.look === "string" && p.look in this.people, handed = met && /^(give|receive)$/.test(clip), slow = still ? 1 : 1 - Math.exp(-real * 3);
    face.blink = Math.max(shut, mood.lids * (1 - face.smile) + clamp(-face.eyeY, 1) * 0.16);
    for (const [name, to] of [["smile", handed ? 0.95 : p.nod > 0 || met ? 0.6 : p.talk > 0 ? 0.4 : 0.05 + mood.smile], ["brow", handed ? 0.5 : mood.brow + (p.talk > 0 ? 0.25 * Math.max(0, Math.sin(this.time * 2.3)) : 0)], ["frown", handed || met ? 0 : (p.task && p.task.what !== "ask" ? 0.14 : 0) + mood.frown]]) face[name] += (to - face[name]) * slow;
    face.jaw += ((p.talk > 0 ? Math.max(0, 0.13 + 0.2 * Math.sin(this.time * 17) * Math.sin(this.time * 6.1) + 0.07 * Math.sin(this.time * 29)) : 0) - face.jaw) * (1 - Math.exp(-real * 22));
    const morph = { blink: face.blink, smile: face.smile, frown: face.frown, brow: face.brow, jaw: face.jaw, look_l: Math.max(0, face.eyeX), look_r: Math.max(0, -face.eyeX), look_u: Math.max(0, face.eyeY), look_d: Math.max(0, -face.eyeY) };
    for (const m of this.faces) for (const [name, i] of Object.entries(m.morphTargetDictionary)) m.morphTargetInfluences[i] = morph[name] ?? 0;
  }
  /** Turns a bone about an axis of the world. */
  lean(bone, about, angle) {
    bone.parent.getWorldQuaternion(q);
    k.setFromAxisAngle(about, angle).multiply(q).premultiply(q.invert());
    bone.quaternion.premultiply(k);
    bone.updateMatrixWorld(true);
  }
  close() { this.mixer.stopAllAction(); this.root.traverse((o) => { if (o.isMesh) { o.geometry.dispose(); o.material.dispose(); o.skeleton?.dispose(); } }); Object.values(this.pictures).forEach((t) => { t.dispose(); t.image?.close?.(); }); }
}

/** Merle on its perch, on the back of a chair, or on the way. */
export class Bird {
  constructor(gltf, pictures) {
    this.root = gltf.scene; this.pictures = pictures; this.mixer = new AnimationMixer(this.root); this.clips = {}; this.now = ""; this.time = 0; this.next = 2; this.idle = "perch"; this.eyes = new Vector3();
    this.root.traverse((o) => { if (o.isMesh) { o.castShadow = o.receiveShadow = true; o.frustumCulled = false; const looks = maps(o.material, pictures); lit(Object.assign(o.material, looks, looks.map && { color: new Color(0xffffff) })); } });
    for (const clip of gltf.animations) {
      const action = this.clips[clip.name] = this.mixer.clipAction(clip);
      if (/^(takeoff|land|hop)$/.test(clip.name)) { action.setLoop(LoopOnce, 1); action.clampWhenFinished = true; }
    }
  }
  play(name) {
    if (name === this.now || !this.clips[name]) return;
    const next = this.clips[name], last = this.clips[this.now];
    next.reset().play();
    if (last) next.crossFadeFrom(last, 0.16, false);
    this.now = name;
  }
  update(dt, bird, anchors, face) {
    this.time += dt;
    const spot = (at) => anchors[at === "perch" ? "perch" : "perch." + at], to = spot(bird.at);
    if (!to) return;
    if (bird.from) {
      const { takeoff, land } = this.clips, about = takeoff?.getClip(), wait = (about?.userData.leave ?? 0) / bird.long, u = Math.max(0, (bird.t - wait) / (1 - wait));      // its legs push first
      const from = spot(bird.from) ?? to, t = smooth(u) * 0.7 + u * 0.3, rise = 0.35 + 0.12 * from.at.distanceTo(to.at);
      this.root.position.lerpVectors(from.at, to.at, t); this.root.position.y += Math.sin(Math.PI * Math.min(1, u * 1.06)) * rise;
      const along = Math.atan2(to.x - from.x, to.z - from.z), e = smooth((bird.t - 0.82) / 0.18), s = smooth(bird.t / 0.12);
      this.root.rotation.set(-0.35 * Math.cos(Math.PI * bird.t) * (1 - e), from.turn + wrap(along - from.turn) * s + wrap(to.turn - along) * e, 0, "YXZ");
      const left = (1 - bird.t) * bird.long;
      this.play(land && left < (land.getClip().userData.touch ?? 0.4) ? "land" : about && bird.t * bird.long < about.duration ? "takeoff" : "fly");
    } else {
      this.root.position.copy(to.at); this.root.rotation.set(0, to.turn, 0, "YXZ");
      if (this.time > this.next) { this.next = this.time + 2.5 + Math.random() * 5; this.idle = this.idle === "perch" && Math.random() < 0.7 ? "look" : bird.sing ? "sing" : "perch"; }
      const { land } = this.clips;
      if (this.now === "fly" && this.clips.hop) { this.play("hop"); this.rests = this.time + this.clips.hop.getClip().duration; }
      else if (this.now === "land") this.rests ??= this.time + land.getClip().duration - (land.getClip().userData.touch ?? 0.4);
      if (!(this.time < this.rests)) { this.rests = null; this.play(bird.sing ? "sing" : this.idle); }
      if (face && bird.at !== "perch") this.root.rotation.y = to.turn + clamp(wrap(Math.atan2(face.x - to.x, face.z - to.z) - to.turn), 0.7);
    }
    this.mixer.update(dt);
    this.eyes.copy(this.root.position); this.eyes.y += 0.12;
  }
  close() { this.mixer.stopAllAction(); this.root.traverse((o) => { if (o.isMesh) { o.geometry.dispose(); o.material.dispose(); } }); Object.values(this.pictures).forEach((t) => { t.dispose(); t.image?.close?.(); }); }
}
