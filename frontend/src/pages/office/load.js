// The files of the office: models as deflated GLB without images, images apart. The site's policy refuses WebAssembly and
// blob: addresses, so nothing here decodes in WebAssembly nor makes an address.
import { LinearFilter, LinearMipmapLinearFilter, RepeatWrapping, SRGBColorSpace, Texture } from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

async function fetched(url, signal) {
  const answer = await fetch(url, { signal });
  if (!answer.ok) throw new Error(`${answer.status} ${url}`);
  return answer;
}

const DATA = /(^|-)(n|normal|r|rough|orm)$/;                 // numbers, not colours
/** The pictures of a material: those it names itself (its extras), or those that bear its name: <material>, then -n or
    -normal, -r or -rough, -orm. pictures: {part: texture}. */
export function maps(material, pictures) {
  const { maps: own, map, normal, orm: parts, repeat = 1 } = material.userData, out = {};
  if (own || map) {
    for (const [slot, file] of Object.entries(own ?? { map, normalMap: normal, roughnessMap: parts, metalnessMap: parts })) {
      const t = file && pictures[file.replace(/^office-/, "").replace(/-\d+\.webp$/, "").replace(/^[a-z]+-?/, "")];
      if (t) { t.repeat.set(repeat, repeat); out[slot] = t; }
    }
    return out;
  }
  const of = (...ends) => ends.map((end) => pictures[material.name + end]).find(Boolean), orm = of("-orm"), rough = of("-r", "-rough") ?? orm;
  const found = { map: of(""), normalMap: of("-n", "-normal"), roughnessMap: rough, metalnessMap: orm };
  for (const [slot, t] of Object.entries(found)) if (t) out[slot] = t;
  return out;
}

/** A model: {scene, animations}. */
export async function model(url, signal) {
  const answer = await fetched(url, signal);
  const bytes = await new Response(answer.body.pipeThrough(new DecompressionStream("deflate"))).arrayBuffer();
  return new GLTFLoader().parseAsync(bytes, "");
}

/** An image as a texture; name: what it is, for the ones that hold numbers; around: a view all round, which three.js reads
    from the bottom up; light: a light map, whose neighbours in the picture are not neighbours in the room. */
export async function picture(url, signal, { name = "", around = false, light = false } = {}) {
  const image = await createImageBitmap(await (await fetched(url, signal)).blob(), { premultiplyAlpha: "none", colorSpaceConversion: "none", ...(around && { imageOrientation: "flipY" }) });
  const texture = new Texture(image);
  Object.assign(texture, { flipY: false, generateMipmaps: !light, minFilter: light ? LinearFilter : LinearMipmapLinearFilter, wrapS: RepeatWrapping, wrapT: RepeatWrapping, anisotropy: 8, needsUpdate: true });
  if (!DATA.test(name)) texture.colorSpace = SRGBColorSpace;
  return texture;
}
