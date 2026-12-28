// The office of the support page in real time: OFFICE.open(canvas, options), built apart into web/app/office.js. The page
// says in words all that happens here; this only shows it. The story (office/story.js) decides who moves; this file draws it.
import { Color, ColorManagement, DirectionalLight, EquirectangularReflectionMapping, PCFShadowMap, PMREMGenerator, PointLight, Scene, Vector3, WebGLRenderer } from "three";
import { Eye } from "./office/camera.js";
import { Film } from "./office/film.js";
import { model, picture } from "./office/load.js";
import { Bird, Person, carried } from "./office/person.js";
import { NEAR, Room, shared } from "./office/room.js";
import { AGENTS, Story, floor } from "./office/story.js";

ColorManagement.enabled = true;

// how the camera and what is not baked (people, letter, bird) take the light of each hour; its strength comes with the room.
// key: the light that throws their shadows when there is no sun, the lamps overhead
const HOURS = {
  day: { air: 0.00015, glow: 0.045, exposure: 1.35, behind: 0.3, mirror: 1, people: 1, lamps: 0, screens: 0, shade: 0.18, dim: 0.5, glare: 5, wall: [0.62, 0.57, 0.52], tint: [1.02, 1, 0.975] },
  night: { air: 0, glow: 0.07, exposure: 1.55, behind: 0.45, mirror: 1, people: 0.55, lamps: 1.4, screens: 0.3, shade: 0.12, dim: 0.3, glare: 0.3, wall: [0.3, 0.23, 0.165], key: 1.7, colour: 0xffcfa3, tint: [1.02, 1, 0.97] },
};
const OVERHEAD = [0.12, 1, 0.3];                             // where the lamps are from anybody
// from the best picture to the lightest: pixel ratio, depth of field, samples (with fewer than four, hair is made of dots), shadow map, frames between two pictures, sun in the air
const STEPS = [{ ratio: 2, blurs: true, samples: 4, shadow: 2048, every: 1, air: true }, { ratio: 2, blurs: false, samples: 4, shadow: 1024, every: 1, air: true }, { ratio: 1.5, blurs: false, samples: 4, shadow: 1024, every: 1 }, { ratio: 1.1, blurs: false, samples: 4, shadow: 1024, every: 1 }, { ratio: 1, blurs: false, samples: 4, shadow: 512, every: 2 }];
const SLOW = 21, FRAME = 1000 / 62;                          // ms: above it a picture is late; faster screens are not followed

export function open(canvas, { assets, dark = false, calm = false, onReady, onFail } = {}) {
  const stop = new AbortController(), { signal } = stop, scene = new Scene(), started = [], people = {}, hands = {};
  let renderer, film, room, eye, story, bird = null, busy = new Set(), sharp = null, wanted = "letter", hour = dark ? "night" : "day", lights = {}, ready = false;
  let paused = false, seen = true, closed = false, lost = 0, level = 0, pace = 0, frames = 0, count = 0, last = 0, asked = 0, dirty = true, fade = 0, beam = null, width = 0, height = 0, replaying = false;

  function fail(reason) {
    if (closed) return;
    console.warn("office:", reason);
    close();
    onFail?.(String(reason));
  }

  // ---------------------------------------------------------------- the picture
  // two lights as one: the first sees people, the letter and the bird, again for each picture; the second sees the room, once
  const key = new DirectionalLight(0xffffff, 1), panes = new DirectionalLight(0xffffff, 0), lamps = AGENTS.map(() => new PointLight(0xffb469, 0, 3.4, 2)), screens = AGENTS.map(() => new PointLight(0xc4dcff, 0, 1.8, 2));
  const corner = new Vector3(), eyes = {};

  function relight() {
    const now = HOURS[hour], set = lights[hour], gain = (what) => room.about[what]?.[hour]?.gain ?? 1, sun = room.about.sun?.[hour], shines = sun?.strength > 0;
    room.light({ map: set.map, view: set.view, strength: gain("light"), seen: gain("view"), mirror: now.mirror * gain("env"), wall: new Color(...now.wall) });
    scene.environment = set.around; scene.environmentIntensity = now.people * gain("env");
    scene.background = set.env; scene.backgroundIntensity = now.behind * gain("env"); scene.backgroundBlurriness = 0.12;      // the side of the room that was left open
    if (shines) key.color.setRGB(...sun.colour); else key.color.set(now.colour ?? 0xffffff);
    beam = shines ? { colour: sun.colour.map((c) => c * sun.strength * now.air), towards: new Vector3(...sun.towards).normalize(), matrix: panes.shadow.matrix } : null;
    key.intensity = shines ? sun.strength : now.key ?? 0; shared.shade.value = now.shade; shared.dim.value = now.dim; shared.glare.value = now.glare;
    lamps.forEach((l) => { l.intensity = now.lamps; }); screens.forEach((l) => { l.intensity = now.screens; });
    for (const [light, high] of [[key, 2.1], [panes, 3.6]]) {
      const { camera } = light.shadow, low = [9, 9, 9], top = [-9, -9, -9];
      light.position.fromArray(shines ? sun.towards : OVERHEAD).normalize().multiplyScalar(12);
      camera.position.copy(light.position); camera.lookAt(light.target.position); camera.updateMatrixWorld();
      for (let i = 0; i < 8; i++) corner.set(i & 1 ? 5.1 : -5.1, i & 2 ? high : 0, i & 4 ? 4 : -3.8).applyMatrix4(camera.matrixWorldInverse).toArray().forEach((x, k) => { low[k] = Math.min(low[k], x); top[k] = Math.max(top[k], x); });
      Object.assign(camera, { left: low[0], right: top[0], bottom: low[1], top: top[1], near: -top[2] - 0.3, far: -low[2] + 0.3 }).updateProjectionMatrix();
    }
    // what the sun reaches through the windows: only the room stops it here
    const all = [];
    scene.traverse((o) => { if (o.isMesh) { all.push([o, o.castShadow]); o.castShadow = shines && room.solid.includes(o); } });
    panes.shadow.needsUpdate = true;
    film.once(scene, eye.camera);
    all.forEach(([o, casts]) => { o.castShadow = casts; });
    dirty = true;
  }
  function resize() {
    const box = canvas.getBoundingClientRect(), step = STEPS[level];
    if (!box.width || !box.height) return;
    const ratio = Math.min(step.ratio, window.devicePixelRatio || 1);
    width = box.width; height = box.height;
    if (eye) eye.aspect = width / height;
    renderer.setPixelRatio(ratio);
    renderer.setSize(width, height, false);
    film.size(renderer.domElement.width, renderer.domElement.height, step);
    if (key.shadow.mapSize.x !== step.shadow) { key.shadow.mapSize.set(step.shadow, step.shadow); key.shadow.map?.dispose(); key.shadow.map = null; key.shadow.radius = step.shadow / 340; }
    dirty = true;
  }
  /** Slower than the screen for a while: a lighter picture, for good. */
  function measure(took) {
    if (took > 250) return;                                  // a pause of the page, not of the picture
    pace += (Math.min(took, 80) - pace) * 0.05;
    if (++count < 50 || pace < SLOW * STEPS[level].every || level === STEPS.length - 1) return;
    level++; count = 0; pace = 0;
    resize();
  }

  // ---------------------------------------------------------------- where people look
  const spot = new Vector3(), forward = new Vector3();
  function point(person, p) {
    const at = (name, up = 0) => { const a = room.anchors[name]; return a ? spot.copy(a.at).setY(a.y + up) : null; };
    const ahead = () => spot.set(p.x + Math.sin(p.turn) * 3, 1.25, p.z + Math.cos(p.turn) * 3);
    const look = p.look, letter = room.letter;
    if (look === "letter" && letter.visible && (story.letter.who === p.id || story.letter.at === "in" || p.up)) return p.up && story.letter.at === "hand" ? ahead() : letter.position;
    if (story.call.off && story.call.who === p.id && story.takes[p.id].call_up) return ahead();      // the handset is at the ear
    if (look === "phone") return at("phone." + p.id, 0.05) ?? ahead();
    if (look === "bird" && bird) return bird.eyes;
    if (look === "screen") return at("screen." + p.id) ?? ahead();
    if (people[look]) { const d = people[look].eyes; if (!p.up || Math.hypot(d.x - p.x, d.z - p.z) < 3) return d; }
    if (p.up) return ahead();
    if (p.task || busy.has(p.id)) return (person.wander > 0.25 ? at("screen." + p.id) : at("letter." + p.id)) ?? ahead();
    const walker = AGENTS.find((id) => story.people[id].up), chance = person.wander ?? 0.5;
    if (walker && walker !== p.id && chance < 0.6 && people[walker]) return people[walker].eyes;
    if (bird && story.bird.from && chance < 0.8) return bird.eyes;
    if (chance < 0.62) return at("screen." + p.id) ?? ahead();
    if (chance < 0.8) return at("window", 0) ?? spot.set(p.x * 0.4, 1.9, -3.5);
    if (chance < 0.88 && bird) return bird.eyes;
    return ahead();
  }

  // ---------------------------------------------------------------- one picture
  /** What the picture is about: {at: "desk", "hand", "walk" or a box, who, to, what}, or null for the whole room. */
  function subject() {
    const f = story.focus, p = story.people[f?.who];
    if (wanted === null) return null;
    if (wanted !== "letter") return { at: "desk", who: wanted };
    // the last steps of a walk are seen from the place it goes to, and at one's own desk for what is done there next
    if (f?.at === "walk" && f.to === f.who && p.left < 0.9) return { at: "desk", who: f.who, what: "read" };
    if (f?.at === "walk" && f.to !== f.who && p.up && p.left < 1.25) return people[f.to] ? { ...f, at: "hand" } : { at: f.to === "in" ? "mailbox" : f.to, who: f.who };
    // when the next step waits, nobody is watched getting up from elsewhere: the end of the walk comes at once
    if (f?.at === "walk" && p.clip === "stand_up" && story.behind && eye.focus?.at === "desk" && eye.focus.who === f.who) return eye.focus;
    return f;
  }
  /** Everybody as a head and a few balls, for what hides what: as they are, or as they will be once they are where the picture is about. */
  function cast(focus) {
    const spot = { desk: "seat." + focus?.who, hand: "visit." + focus?.to, mailbox: "stand.mailbox", tray: "stand.owner", out: "stand.out" }[focus?.at], sits = focus?.at === "desk";
    return Object.fromEntries(AGENTS.map((id) => {
      const p = story.people[id], there = focus?.who === id && (!sits || p.up) && room.anchors[spot], { x, z, turn } = there || p, up = there ? !sits : p.up;
      const head = there ? new Vector3(x, sits ? 1.26 : people[id].tall - 0.12, z) : people[id].eyes.clone(), front = new Vector3(Math.sin(turn), 0, Math.cos(turn)), way = [];
      const body = (x, z, top) => up ? [[0, 0.16], [0.3, 0.21], [0.55, 0.21], [0.78, 0.2], [1.1, 0.15], [1.4, 0.13]].map(([low, r]) => ({ x, y: top - low, z, r })) : [{ ...head, r: 0.17 }, { x, y: 0.94, z, r: 0.22 }, { x, y: 0.62, z, r: 0.22 }, { x: x + front.x * 0.35, y: 0.52, z: z + front.z * 0.35, r: 0.18 }];
      const few = (list, n) => { const every = Math.max(1, Math.ceil(list.length / n)); return list.filter((q, i) => i % every === 0 || i === list.length - 1); };
      if (p.way && !there) way.push(...few(p.way.filter((q) => p.way.at(-1).s - q.s <= p.left + 0.01), 7));
      const lane = there && !sits ? few(story.ground.path(spot, "seat." + id), 9) : way;                // whoever is there will go home
      return [id, { id, up, head, front, balls: body(head.x, head.z, head.y), way, lane, trail: lane.map((q) => ({ id, soon: true, balls: [[0, 0.2], [0.4, 0.22], [0.8, 0.2]].map(([low, r]) => ({ x: q.x, y: 1.6 - low, z: q.z, r })) })) }];
    }));
  }
  function draw(dt, calmly) {
    const evening = hour === "night", now = HOURS[hour], cuts = story.cut, still = calmly || cuts;      // where the story cuts, everybody is at once as they will be
    story.cut = false;
    AGENTS.forEach((id, i) => {
      const person = people[id], p = story.people[id], seat = room.anchors["seat." + id];
      person.update(dt * story.rate, dt, p, { point, busy: busy.has(id) && !p.task, still, target: { x: seat.x, z: seat.z, turn: seat.turn } });
      hands[id] = (p.clip === "receive" && person.bones[story.takes[id].takes]) || person.hold;
      screens[i].intensity = now.screens + p.flash * 0.45;        // what the bird brought lights the face
    });
    bird?.update(still ? 0 : dt * Math.min(1.6, story.rate), story.bird, room.anchors, people[story.bird.at]?.eyes);
    room.update(still ? 1 : dt * story.rate, story, { hands, evening, busy });
    AGENTS.forEach((id, i) => {                              // what the floor and the chairs lose of their light
      const b = people[id].bones;
      [b.foot_l, b.foot_r, b.pelvis].forEach((bone, k) => { if (!bone) return; bone.getWorldPosition(spot); NEAR[i * 3 + k].set(spot.x, spot.y, spot.z, k === 2 ? 0.2 : 0.085); });
    });
    const f = subject(), about = f?.at === "hand" ? f.to : f?.who, hand = people[about]?.bones;
    ["middle_02_l", "middle_02_r"].forEach((name, i) => { if (hand?.[name]) hand[name].getWorldPosition(spot); else spot.set(0, -9, 0); NEAR[15 + i].set(spot.x, spot.y, spot.z, 0.05); });      // and the desk, under the hands one looks at
    eye.aim(f, cast, { hurry: story.rate > 1.5, at: calmly, cut: cuts && !calmly });
    eye.update(dt, width / height, calmly, story.people, eyes);
    story.viewed = eye.since;
    // metres in focus and how open the lens is: one person stands out; two who meet, or a place, are seen whole. Pulled, but where the view is cut
    const { position } = eye.camera, face = people[about] && position.distanceTo(people[about].eyes);
    const other = f?.at === "hand" ? people[f.who] : f?.what === "ask" && story.bird.at === about && !story.bird.from ? bird : null;
    const lens = [other ? (face + position.distanceTo(other.eyes)) / 2 : face ?? eye.distance, face && !other ? 0.8 : 0.35], pull = calmly || !sharp ? 1 : 1 - Math.exp(-dt * 5);
    sharp = lens.map((to, i) => (pull === 1 ? to : sharp[i] + (to - sharp[i]) * pull));
    frustum(evening);
    film.fade = fade = Math.max(0, fade - dt / 0.45);
    film.render(scene, eye.camera, { exposure: now.exposure, tint: new Vector3(...now.tint), focus: sharp[0], open: STEPS[level].blurs ? sharp[1] : 0, time: calmly ? 0 : (last / 40 | 0) % 997, dim: 1, glow: now.glow, sun: beam && Object.assign(beam, { map: panes.shadow.map.depthTexture ?? panes.shadow.map.texture }) });
  }
  /** People out of the picture are not drawn: their shadow neither, so the margin is wide. */
  function frustum() {
    const { camera } = eye;
    for (const person of Object.values(people)) {
      forward.set(0, 0, -1).applyQuaternion(camera.quaternion); spot.copy(person.root.position).setY(0.9).sub(camera.position);
      const along = spot.dot(forward), across = Math.sqrt(Math.max(0, spot.lengthSq() - along * along)), half = Math.tan(camera.fov * Math.PI / 360) * Math.hypot(1, camera.aspect);
      person.root.visible = across - 1.8 < Math.max(0.2, along) * half * 1.05;
    }
  }
  function loop(now) {
    asked = 0;
    if (!running()) return;
    const took = now - last;
    if (!calm && last && took < FRAME - 3) { again(); return; }              // a 120 Hz screen: every other picture is enough
    if (!calm && STEPS[level].every > 1 && last && took < FRAME * 2 - 3) { again(); return; }
    const dt = last ? Math.min(0.1, took / 1000) : 1 / 60;
    if (last && !calm) measure(took);
    last = now;
    try {
      if (!calm) { story.tick(dt); draw(dt, false); again(); }
      else if (dirty || fade > 0) { dirty = false; draw(fade > 0 ? dt : 0, true); if (fade > 0 || eye.pointers.size) again(); else last = 0; }
    } catch (error) { fail(error?.message || error); }
  }
  const running = () => ready && !paused && seen && !closed && !lost && !document.hidden;
  const again = () => { if (!asked && running()) asked = requestAnimationFrame(loop); };
  const wake = () => { dirty = true; if (calm || !asked) { if (!asked) last = calm ? last : 0; again(); } };
  /** The next picture is another view: a clean cut, as in a film; where nothing moves, one picture melts into the other. */
  const cut = () => { sharp = null; if (!calm || !film?.kept) return; film.keep(); fade = 1; };

  // ---------------------------------------------------------------- the files
  async function load() {
    const names = Object.keys(assets ?? {}), of = (owner) => names.filter((n) => (n.startsWith(owner + "-") || n === owner + ".webp") && n.endsWith(".webp"));
    const pictures = async (owner, skip = []) => Object.fromEntries(await Promise.all(of(owner).map((n) => [n, n.slice(owner.length + 1, -5)]).filter(([, part]) => !skip.includes(part))
      .map(async ([n, part]) => [part, await picture(assets[n], signal, { name: part })])));
    const missing = ["room.bin", ...["day", "night"].flatMap((h) => [`room-${h}.webp`, `env-${h}.webp`, `view-${h}.webp`]), ...AGENTS.map((id) => id + ".bin")].find((n) => !assets?.[n]);
    if (missing) throw new Error("no " + missing);
    renderer = new WebGLRenderer({ canvas, antialias: false, alpha: false, powerPreference: "high-performance", stencil: false });
    renderer.shadowMap.enabled = true; renderer.shadowMap.type = PCFShadowMap;
    renderer.debug.onShaderError = (gl, program, vertex, fragment) => fail("shader: " + (gl.getShaderInfoLog(fragment) || gl.getShaderInfoLog(vertex) || gl.getProgramInfoLog(program)));
    canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); lost = setTimeout(() => fail("context"), 8000); }, { signal });
    canvas.addEventListener("webglcontextrestored", async () => { clearTimeout(lost); lost = 0; try { film.kept = false; resize(); await surroundings(); relight(); again(); } catch (error) { fail(error); } }, { signal });
    film = new Film(renderer);
    const whole = (owner) => { const file = Promise.all([model(assets[owner + ".bin"], signal), pictures(owner)]); file.catch(() => { /* told where it is awaited */ }); return file; };
    const files = AGENTS.map((id) => [id, whole(id)]), merle = assets["merle.bin"] ? whole("merle") : Promise.reject(new Error("no file")); merle.catch(() => { /* idem */ });
    const light = Object.fromEntries(["day", "night"].flatMap((h) => [`room-${h}`, `env-${h}`, `view-${h}`]).map((n) => [n, picture(assets[n + ".webp"], signal, { around: n.startsWith("env"), light: n.startsWith("room") })]));
    const [gltf, textures] = await Promise.all([model(assets["room.bin"], signal), pictures("room", ["day", "night"]), ...Object.values(light)]);
    room = new Room(gltf, textures);
    for (const [id, { cased }] of Object.entries(room.phones)) for (const o of cased) o.material = carried(o.material.clone(), id, room.anchors["phone." + id]);
    for (const h of ["day", "night"]) {
      const [map, env, view] = await Promise.all([light[`room-${h}`], light[`env-${h}`], light[`view-${h}`]]);
      map.channel = 1;
      lights[h] = { map, env, view };
    }
    await surroundings();
    scene.add(room.scene, key, panes);
    for (const { shadow } of [key, panes]) { shadow.mapSize.set(2048, 2048); shadow.bias = -0.0006; shadow.normalBias = 0.03; shadow.radius = 2; }
    key.castShadow = panes.castShadow = true; panes.shadow.autoUpdate = false;
    AGENTS.forEach((id, i) => { const a = room.anchors["lamp." + id]; if (a) { lamps[i].position.copy(a.at); lamps[i].position.y -= 0.05; } const s = room.anchors["screen." + id]; if (s) { screens[i].position.copy(s.at).addScaledVector(s.front, 0.1); screens[i].position.y -= 0.2; } });
    scene.add(...lamps, ...screens);
    room.clock(Date.now());
    story = new Story(floor(room.anchors, room.links));
    eye = new Eye(canvas, room.anchors, { cut, wake, between: (...line) => room.between(...line), free: (p) => room.clear(p) });
    if (matchMedia("(pointer: coarse)").matches || canvas.clientWidth < 700) level = 1;
    resize();
    relight();
    // the people one after the other, then the bird. The page shows a still picture of this until all are at their desk
    for (const [id, file] of files) {
      const person = new Person(id, ...await file);
      if (closed) return;
      people[id] = person; hands[id] = person.hold; eyes[id] = person.eyes; person.people = people; person.tall ??= person.bones[id]?.userData.tall ?? 1.72;
      Object.assign(story.takes[id], person.life(), gestures(person));
      const p = story.people[id];
      person.root.position.set(p.x, 0, p.z); person.root.rotation.y = p.turn;
      renderer.compile(person.root, eye.camera, scene);
      await new Promise((done) => setTimeout(done));         // a breath for the page between two people
      if (closed) return;
    }
    for (const id of AGENTS) scene.add(people[id].root);
    try { const [body, looks] = await merle; if (closed) return; bird = new Bird(body, looks); scene.add(bird.root); } catch (error) { if (closed) return; console.warn("office: the bird", error?.message); }      // the office works without it
    started.splice(0).forEach((does) => does());
    draw(0, true);
    ready = true; dirty = false;
    again();
    onReady?.();
    const watch = new ResizeObserver(() => { if (!closed && (Math.abs(canvas.clientWidth - width) > 0.5 || Math.abs(canvas.clientHeight - height) > 0.5)) { resize(); again(); } });
    watch.observe(canvas);
    const near = new IntersectionObserver(([entry]) => { seen = entry.isIntersecting; last = 0; again(); });
    near.observe(canvas);
    document.addEventListener("visibilitychange", () => { last = 0; if (document.hidden) return; if (!replaying && story.late > 40) jump(); again(); }, { signal });
    const minute = setInterval(() => { room.clock(Date.now()); wake(); }, 20000);
    signal.addEventListener("abort", () => { watch.disconnect(); near.disconnect(); clearInterval(minute); clearTimeout(lost); });
  }
  /** What the story has to know of the gestures only some files have: how long, and when a hand is on the letter or the phone. */
  function gestures({ clips }) {
    const out = {};
    for (const [name, ...moments] of [["receive", ["contact", "received"], ["down", "laid"]], ["call_up", ["contact", "lifted"]], ["call_down", ["contact", "rested"]]]) {
      const clip = clips[name]?.getClip(), about = clip?.userData ?? {};
      if (clip && moments.every(([key]) => about[key]) && (name === "receive" || clips.call)) { out[name] = clip.duration; for (const [key, as] of moments) out[as] = about[key]; if (about.hold) out.takes = about.hold; }
    }
    return out;
  }
  /** What surrounds the people as light, from a picture of the room; also after the context was lost. */
  async function surroundings() {
    const maker = new PMREMGenerator(renderer);
    for (const h of ["day", "night"]) {
      const set = lights[h];
      set.env.mapping = EquirectangularReflectionMapping;
      set.around?.dispose?.();
      set.around = maker.fromEquirectangular(set.env).texture;
    }
    maker.dispose();
  }

  // ---------------------------------------------------------------- what the page asks
  const soon = (does) => (...given) => { if (closed) return; if (ready) does(...given); else started.push(() => does(...given)); };
  /** Everything that waits, at once: the page was hidden, or movement is not wanted. */
  function jump() { cut(); story.finish(); wake(); }
  function close() {
    if (closed) return;
    closed = true; stop.abort(); cancelAnimationFrame(asked); clearTimeout(lost);
    eye?.close(); bird?.close(); Object.values(people).forEach((p) => p.close()); room?.close(); film?.close();
    for (const set of Object.values(lights)) for (const t of Object.values(set)) if (t?.isTexture) { t.dispose(); t.image?.close?.(); }
    key.shadow.map?.dispose(); scene.clear();
    renderer?.dispose(); renderer?.forceContextLoss();
  }
  load().catch((error) => { if (!closed) fail(error?.message || error); });

  return {
    show: soon((steps) => { replaying = false; cut(); story.show(steps ?? []); eye.touched = -99; eye.since = 99; wake(); }),
    play: soon((step) => { if (!story.push(step)) return; if (calm) jump(); else wake(); }),
    replay: soon((steps, onStep, onEnd) => {
      cut(); story.show([]); replaying = true; eye.since = 99;
      steps.forEach((s) => story.push(s));
      story.tempo = Math.max(1, Math.min(1.9, story.late / 60));
      story.onStep = (s) => onStep?.(s); story.onEnd = () => { replaying = false; story.tempo = 0; onEnd?.(); };
      if (calm) slides(); else wake();
    }),
    presence: soon((list) => { busy = new Set(list ?? []); wake(); }),
    theme: soon((on) => { const next = on ? "night" : "day"; if (next === hour) return; cut(); hour = next; relight(); wake(); }),
    calm: soon((on) => { if (calm === !!on) return; calm = !!on; last = 0; if (calm) jump(); wake(); }),
    focus: soon((what) => { wanted = what === undefined ? "letter" : what; eye.since = 99; if (calm) cut(); wake(); }),
    pause: soon((on) => { paused = !!on; last = 0; if (!paused && !replaying && story.late > 40) jump(); wake(); }),
    close,
    /** Where the heads are, in pixels of the page from the canvas's corner. */
    places() {
      if (!ready || closed) return {};
      const at = eye.camera.position, k = height / 2 / Math.tan(eye.camera.fov * Math.PI / 360), px = (y) => (1 - y) / 2 * height;
      const all = AGENTS.map((id) => {
        const head = people[id].eyes, far = at.distanceTo(head);
        spot.copy(head).project(eye.camera);
        const own = { id, far, x: (spot.x + 1) / 2 * width, middle: px(spot.y), r: 0.15 * k / far, visible: spot.z < 1 && Math.abs(spot.x) < 1 && Math.abs(spot.y) < 1 };
        return Object.assign(own, { y: own.middle - 0.24 * k / far });
      });
      const bodies = Object.values(cast());
      // a name is written over its own head: not while one view melts into the next, when somebody or a piece of furniture hides that head, or on the head of another
      return Object.fromEntries(all.map((a) => [a.id, { x: a.x, y: a.y, visible: a.visible && fade < 0.4 && a.y > 0 && !room.between(at, people[a.id].eyes, 0.15) && eye.past(at, people[a.id].eyes, bodies, { own: true, of: a.id, short: 0.1 }) > 0.5
        && !all.some((b) => b !== a && b.visible && Math.abs(b.x - a.x) < b.r + 30 && b.middle + b.r > a.y - 24 && b.middle - b.r < a.y) }]));
    },
  };

  /** A story told without movement: one step after the other, each a dissolve. */
  function slides() {
    const next = () => {
      if (closed || !calm || !replaying) return;
      const step = story.queue.shift();
      if (!step) { const end = story.onEnd; story.onEnd = null; end?.(); return; }
      const rest = story.queue; story.queue = [step];
      cut(); const ended = story.onEnd; story.onEnd = null; story.finish(); story.onEnd = ended; story.queue = rest;
      wake(); setTimeout(next, 2200);
    };
    next();
  }
}
