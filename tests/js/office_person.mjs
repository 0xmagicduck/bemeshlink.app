// The people of the office under Node, from their published files: the light around them, their hair, where they look, what their
// face does. argv: person.js, the folder of the files. Needs the packages of the page (three.js).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { inflateSync } from "node:zlib";
const { Person, around, carried } = await import(pathToFileURL(process.argv[2])).catch((e) => { if (e.code === "ERR_MODULE_NOT_FOUND") { console.log("three.js is not installed"); process.exit(0); } throw e; });
const { MeshStandardMaterial, Vector3 } = await import(new URL("frontend/node_modules/three/build/three.module.js", pathToFileURL(process.cwd() + "/")));
const { GLTFLoader } = await import(new URL("frontend/node_modules/three/examples/jsm/loaders/GLTFLoader.js", pathToFileURL(process.cwd() + "/")));

// light: everywhere on the floor, day and evening, more from above than from below, warmer in the evening
for (let x = -4.5; x <= 4.5; x += 1.5) for (let z = -3; z <= 3; z += 1.5) {
  const l = around(x, z, new Float32Array(72)), mean = (from, k) => { let s = 0; for (let i = 0; i < 12; i++) s += l[from + i * 3 + k]; return s / 12; };
  for (const h of [0, 36]) assert.ok(l[h + 18 + 6 + 1] > l[h + 18 + 9 + 1] * 0.8 && mean(h, 1) > 0.01, `no light at ${x}, ${z}`);
  assert.ok(mean(36, 0) / mean(36, 2) > mean(0, 0) / mean(0, 2), `the evening is not warmer at ${x}, ${z}`);
}

// a telephone is under the light of whoever sits there: with the room's, a cream handset turned orange at the ear in the evening
{
  const uniforms = {}, phone = carried(new MeshStandardMaterial(), "victor", { x: 1, z: -1 });
  phone.onBeforeCompile({ uniforms, vertexShader: "", fragmentShader: "void main() {\n#include <lights_fragment_begin>\n}" });
  assert.deepEqual(uniforms.around.value, around(1, -1, new Float32Array(72)));
  assert.match(readFileSync(new URL("../office.js", pathToFileURL(process.argv[2])), "utf8"), /of Object\.entries\(room\.phones\)\) for \(const o of cased\) o\.material = carried\(/);
}

const names = JSON.parse(readFileSync(`${process.argv[3]}/../office.json`, "utf8"));
const seat = { x: 0, z: 0, turn: 0 }, there = new Vector3(0.3, 1.5, 2);
for (const id of ["lotte", "bram", "ines", "victor", "nora"]) {
  const bytes = inflateSync(readFileSync(`${process.argv[3]}/${names[id + ".bin"]}`));
  const person = new Person(id, await new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), ""), {});
  person.people = { lotte: 1, bram: 1, ines: 1, victor: 1, nora: 1 };
  const p = { x: 0, z: 0, turn: 0, up: false, clip: "sit", speed: 0, nod: 0, talk: 0, look: null };
  const run = (seconds, more, target = there) => { Object.assign(p, more); for (let t = 0; t < seconds; t += 1 / 30) person.update(1 / 30, 1 / 30, p, { point: () => target, busy: false, still: false, target: seat }); };
  const faces = () => { const q = new Vector3(0, 0, 1).applyQuaternion(person.bones.head.getWorldQuaternion(person.bones.head.quaternion.clone()).multiply(person.rest)); return Math.atan2(q.x, q.z); };

  // a line of hair becomes a band across its way, not askew
  const { geometry: hair, userData: { strands } } = person.faces.find((o) => o.geometry.attributes.way), at = (i) => new Vector3().fromBufferAttribute(hair.attributes.position, i);
  let i = 0, askew = 0, all = 0;
  for (const [count, long] of strands) for (let n = 0; n < count; n++, i += long * 2) for (let k = 2; k < long * 2 - 2; k += 2, all++) askew += Math.abs(at(i + k + 1).sub(at(i + k)).normalize().dot(at(i + k + 2).add(at(i + k + 3)).sub(at(i + k - 2)).sub(at(i + k - 1)).normalize()));
  assert.ok(all > 1000 && askew / all < 0.02, `${id}: hair ${all}, ${askew / all}`);

  // the head goes part of the way to what counts, the eyes the rest; and a picture that stands still does not turn it further
  run(3, {}, new Vector3(1.5, 1.2, 1.5));
  assert.ok(faces() > 0.4 && faces() < 0.8 && person.face.eyeX > 0.15, `${id} does not look there: ${faces()}, ${person.face.eyeX}`);
  const before = faces();
  for (let i = 0; i < 60; i++) person.update(0, 0, p, { point: () => new Vector3(1.5, 1.2, 1.5), busy: false, still: false, target: seat });
  assert.ok(Math.abs(faces() - before) < 0.01, `${id}: the head turns by itself`);

  // a smile is for the one who hands the letter over
  run(4, {});
  const alone = person.face.smile;
  run(1.2, { clip: "receive", once: true, look: id === "nora" ? "bram" : "nora" });
  assert.ok(alone < 0.4 && person.face.smile > 0.75, `${id} smiles ${alone} alone, ${person.face.smile} for a colleague`);

  // on the telephone the head stays at the handset, whatever there is to see
  if (id === "nora") continue;
  const ear = () => person.hold.getWorldPosition(new Vector3()).distanceTo(person.bones.head.getWorldPosition(new Vector3()));
  run(3, { clip: "call", once: false, look: null });
  const held = ear();
  run(3, {}, new Vector3(-3, 0.5, 0));
  assert.ok(Math.abs(ear() - held) < 0.02, `${id}: the handset leaves the ear`);
}
