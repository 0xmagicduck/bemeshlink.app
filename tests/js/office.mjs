// The office's story under Node: whole requests played frame by frame; then where its camera goes. argv: story.js, layout.json, camera.js.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const { AGENTS, REACH, Story, floor } = await import(pathToFileURL(process.argv[2]));
const layout = JSON.parse(readFileSync(process.argv[3], "utf8")), rad = (d) => d * Math.PI / 180;

// the anchors as the room's file gives them: a person beside the chair, a visitor in front of the desk (layout.json, "_stand")
const anchors = {}, links = {};
for (const [id, { at, turn }] of Object.entries(layout.seat)) {
  const put = (x, z, t) => ({ x: at[0] + x * Math.cos(rad(turn)) + z * Math.sin(rad(turn)), z: at[2] - x * Math.sin(rad(turn)) + z * Math.cos(rad(turn)), turn: rad(turn + t) });
  const side = { lotte: -1, nora: 1, bram: 1, victor: -1, ines: 1 }[id];
  Object.assign(anchors, { ["seat." + id]: put(0, 0, 0), ["stand." + id]: put(side * 0.8, -0.25, 0), ["visit." + id]: put(side * 0.3, 1.45, 180), ["perch." + id]: put(0.55, 0.8, 200) });
}
for (const [name, { at, turn }] of Object.entries(layout.spots)) anchors[name] = { x: at[0], z: at[2], turn: rad(turn) };
for (const [n, [x, z]] of Object.entries(layout.way)) { anchors["way." + n] = { x, z, turn: 0 }; links[n] = []; }
for (const [a, b] of layout.links) links[a].push(b);
const ground = floor(anchors, links);

// every walk between two places keeps off the desks, once away from one's own chair
const places = ["stand.mailbox", "stand.out", "stand.owner", ...AGENTS.flatMap((id) => ["seat." + id, "visit." + id])];
for (const from of places) for (const to of places) {
  if (from === to) continue;
  const way = ground.path(from, to);
  assert.ok(way.at(-1).s < 16, `${from} to ${to}: ${way.at(-1).s.toFixed(1)} m`);
  assert.ok(Math.hypot(way.at(-1).x - anchors[to].x, way.at(-1).z - anchors[to].z) < 0.01, `${from} to ${to} does not arrive`);
  way.forEach((p, i) => {
    const q = way[i + 1];
    if (!q) return;
    assert.ok(q.s - p.s < 0.2, `${from} to ${to}: a jump`);
    const own = [from, to].filter((n) => n.startsWith("seat.")).some((n) => Math.hypot(p.x - anchors[n].x, p.z - anchors[n].z) < 1);
    if (!own) assert.ok(ground.gap(p) > REACH * 0.7, `${from} to ${to} crosses a desk at ${p.x.toFixed(2)}, ${p.z.toFixed(2)}`);
    for (const n of AGENTS) if (![from, to].includes("seat." + n)) assert.ok(Math.hypot(p.x - anchors["seat." + n].x, p.z - anchors["seat." + n].z) > 0.45, `${from} to ${to} walks into ${n}'s chair at ${p.x.toFixed(2)}, ${p.z.toFixed(2)}`);
  });
}

/** Plays steps given at their time (seconds apart, or a list of times) and checks every frame. All at once, they are a replay, at its own pace. */
function run(steps, gap = 0, dt = 1 / 60, takes = {}) {
  const story = new Story(ground, takes), shown = [], letters = [], when = (i) => gap[i] ?? i * gap, seen = {};
  story.onStep = (s) => shown.push(s.id);
  if (!gap) story.tempo = 1.2;
  let t = 0, i = 0, before = null, late = 0, cuts = 0;
  while (i < steps.length || story.moving) {
    while (i < steps.length && t >= when(i)) story.push(steps[i++]);
    story.tick(dt); t += dt;
    if (story.cut) { cuts++; before = null; story.viewed = 0; story.cut = false; } else story.viewed += dt;      // whoever is suddenly elsewhere is seen from elsewhere
    if (shown.length && shown.length < i && gap) late = Math.max(late, t - when(shown.length));
    seen[story.step?.id] = (seen[story.step?.id] ?? 0) + dt;
    assert.ok(t < 400, "the story does not end");
    const up = AGENTS.filter((id) => story.people[id].up);
    assert.ok(up.length <= 1, `${up} are up together`);
    for (const id of AGENTS) if (before) {
      const p = story.people[id], q = before[id];
      assert.ok(Math.hypot(p.x - q.x, p.z - q.z) < 2.6 * dt, `${id} jumps`);
      assert.ok(Math.abs(Math.atan2(Math.sin(p.turn - q.turn), Math.cos(p.turn - q.turn))) < 11 * dt, `${id} snaps round`);
      if (up.length && up[0] !== id) { const w = story.people[up[0]]; assert.ok(Math.hypot(p.x - w.x, p.z - w.z) > 0.55, `${up[0]} walks into ${id}`); }
      if (p.task) assert.ok(story.step.agent === id && story.step.action === p.task.what, `${id} seems to ${p.task.what}`);
    }
    if (story.letter.at === "hand") assert.ok(story.people[story.letter.who].up || takes[story.letter.who]?.receive, "the letter is in the hand of somebody who sits");
    if (story.call.who) assert.ok(!story.people[story.call.who].up, "somebody walks with the telephone");
    before = Object.fromEntries(AGENTS.map((id) => [id, { ...story.people[id] }]));
    const now = `${story.letter.at}:${story.letter.who}`;
    if (letters.at(-1) !== now) letters.push(now);
  }
  assert.deepEqual(shown, steps.map((s) => s.id));
  return { story, t, letters, late, cuts, seen };
}
let id = 0;
const step = (agent, action, more) => ({ id: ++id, at: 1.8e9 + id, agent, action, ...more });
const whole = [step("lotte", "arrive", { by: "site" }), step("lotte", "collect"), step("lotte", "read"), step("lotte", "pass", { to: "bram", say: "Une question de couverture." }),
  step("bram", "read"), step("bram", "search", { what: "docs" }), step("bram", "ask", { what: "coverage" }), step("bram", "write"), step("bram", "pass", { to: "nora" }),
  step("nora", "check"), step("nora", "send", { by: "site" }), step("nora", "sent", { by: "site" })];

// given all at once and one by one: the same story, never a walk through somebody, nor a cut
const once = run(whole), slow = run(whole, 20);
assert.deepEqual(once.letters, ["null:null", "in:null", "hand:lotte", "desk:lotte", "hand:lotte", "desk:bram", "hand:bram", "desk:nora", "hand:nora", "out:null"].slice(once.letters[0] === "null:null" ? 0 : 1));
assert.equal(slow.letters.at(-1), "out:null");
assert.ok(once.story.lit && once.t < 75, `${once.t.toFixed(0)} s for a whole request`);
assert.ok(!once.cuts && !slow.cuts && slow.late < 0.1, "a story that has the time is cut");
assert.ok(Object.values(once.story.people).every((p) => p.clip === "sit" && !p.task && p.chair < 0.5));
assert.equal(once.story.bird.at, "perch");

// as a true request comes, and faster than anybody works: the picture follows the words within three seconds or so, by cuts that last; the letter still goes
// from desk to desk, and what is shown at the end is the end
for (const [name, gap, takes] of [["true", [0, 1.2, 1.3, 4.3, 4.4, 6.5, 8, 10.5, 15, 15.1, 19.5, 20.2]], ["fast", 0.7], ["steady", 1.6], ["with the gesture", [0, 1.2, 1.3, 4.3, 4.4, 6.5, 8, 10.5, 15, 15.1, 19.5, 20.2], Object.fromEntries(AGENTS.map((id) => [id, { stand_up: 1.87, clear: 0.86, sit_down: 1.87, give: 1.6, given: 0.7, receive: 2.67, received: 1.12, laid: 2.08 }]))]]) {
  const { story, late, cuts, letters, t } = run(whole, gap, 1 / 60, takes);
  assert.ok(late < 4, `${name}: ${late.toFixed(1)} s behind the words`);
  assert.ok(cuts >= 1 && cuts < t / 1.8, `${name}: ${cuts} cuts in ${t.toFixed(0)} s`);
  assert.ok(story.lit && letters.at(-1) === "out:null");
  if (Array.isArray(gap)) assert.ok(letters.includes("desk:bram") && letters.includes("hand:bram") && letters.includes("desk:nora") && letters.includes("hand:nora"), `${name}: ${letters}`);
  console.log(`${name}: at most ${late.toFixed(1)} s behind the words, ${cuts} cuts in ${t.toFixed(0)} s`);
}

// a search of the internet is played as a search; what the scene does not know, it leaves out
assert.equal(run([whole[0], whole[1], step("lotte", "web", { what: "web" })]).story.people.lotte.clip, "type");

// the state after some steps is the same whether they were played or shown at once
const state = (s) => JSON.stringify({ letter: [s.letter.at, s.letter.who], lit: s.lit, bird: s.bird.at, people: AGENTS.map((n) => { const p = s.people[n]; return [p.x.toFixed(3), p.z.toFixed(3), p.clip, p.task?.what, p.up]; }) });
for (let n = 1; n <= whole.length; n++) {
  const shown = new Story(ground);
  shown.show(whole.slice(0, n));
  assert.ok(!shown.moving);
  assert.equal(state(shown), state(run(whole.slice(0, n)).story), `after ${whole[n - 1].action}`);
  if (shown.focus) assert.ok(shown.focus.who ? shown.focus.at === "desk" : ["mailbox", "out"].includes(shown.focus.at), "the view of a state at rest waits for somebody who sits elsewhere");
}

// the other ends: given back once, kept for the owner, taken over by the owner, a second message, a step that is missing
const more = (...list) => run(list.map(([agent, action, extra]) => step(agent, action, extra)));
const kept = more(["lotte", "arrive"], ["lotte", "collect"], ["lotte", "pass", { to: "victor" }], ["victor", "write"], ["victor", "pass", { to: "nora" }], ["nora", "check"],
  ["nora", "pass", { to: "victor" }], ["victor", "write"], ["victor", "hold", { why: "proof" }]);
assert.equal(kept.letters.at(-1), "tray:null");
assert.equal(kept.story.focus, null, "the view stays on the tray for as long as the owner needs");
assert.deepEqual(more(["lotte", "arrive"], ["lotte", "collect"], ["lotte", "pass", { to: "owner" }], ["owner", "hold", { why: "legal" }], ["owner", "send"], ["owner", "sent"], ["owner", "close"]).letters.slice(-3), ["null:null", "out:null", "null:null"]);
assert.equal(more(["lotte", "arrive"], ["lotte", "wait", { why: "budget" }], ["lotte", "collect"], ["ines", "read"], ["lotte", "arrive"], ["lotte", "collect"]).letters.at(-1), "desk:lotte");
const known = new Story(ground);
assert.ok(!known.push(step("lotte", "toString")) && known.push(step("lotte", "arrive")) && !known.push({ ...step("lotte", "arrive"), id: known.last }) && !known.push(step("lotte", "dance")) && !known.push(null));

// what the bird sang is on the screen of the one who asked, before the next step
{
  const story = new Story(ground); let sang = false, arrived = false;
  story.tempo = 1.2; whole.slice(0, 7).forEach((s) => story.push(s));
  while (story.moving) { story.tick(1 / 60); const p = story.people.bram; if (p.task?.data) { arrived = true; assert.ok(sang, "the answer comes before the bird"); } if (story.bird.sing) { sang = true; assert.equal(story.bird.at, "bram"); assert.ok(!story.bird.from); } }
  assert.ok(sang && arrived);
}

// with the gesture, the letter goes from hand to hand and the one who receives it lays it down; both hands are there at the same time
const takes = { bram: { receive: 1.6, received: 0.8, laid: 1.3 }, nora: { receive: 1.6, received: 0.3, laid: 1.3 } }, given = run(whole, 0, 1 / 60, takes);
assert.deepEqual(given.letters.slice(1, 9), ["in:null", "hand:lotte", "desk:lotte", "hand:lotte", "hand:bram", "desk:bram", "hand:bram", "hand:nora"]);
assert.equal(given.letters.at(-1), "out:null");
{
  const story = new Story(ground, takes); let was = "";
  story.tempo = 1.2; whole.forEach((s) => story.push(s));
  while (story.moving) {
    story.tick(1 / 240); const now = `${story.letter.at}:${story.letter.who}`, taker = story.people[story.letter.who];
    if (/hand:lotte|hand:bram/.test(was) && now !== was && story.letter.at === "hand") { const giver = story.people[was.slice(5)]; assert.equal(taker.clip, "receive"); assert.equal(giver.clip, "give"); assert.ok(Math.abs(taker.since - takes[taker.id].received) < 0.03 && Math.abs(giver.since - 0.7) < 0.03, `${giver.id} gives at ${giver.since.toFixed(2)}, ${taker.id} takes at ${taker.since.toFixed(2)}`); }
    was = now;
  }
}

// the telephone: it rings, somebody takes the call and hands it over, the bird helps, what was said is a letter on Lotte's desk
{
  const call = [step("lotte", "ring"), step("lotte", "talk"), step("bram", "talk"), step("bram", "ask", { what: "coverage" }), step("bram", "search"), step("bram", "hangup"), step("lotte", "read"), step("lotte", "pass", { to: "bram" })], story = new Story(ground), seen = [];
  story.tempo = 1.2; call.forEach((s) => story.push(s));
  while (story.moving) { story.tick(1 / 60); const now = `${story.call.at}:${story.call.who}:${story.letter.who}`; if (seen.at(-1) !== now) seen.push(now); if (story.call.at === "talk") assert.ok(story.call.off || story.people[story.call.who].clip === "call_down"); if (["ask", "search"].includes(story.step.action)) assert.deepEqual([story.letter.at, story.call.off, story.people.bram.clip], [null, true, "call"], "the caller is still on the line"); }
  assert.deepEqual(seen, ["ring:lotte:null", "talk:lotte:null", "ring:bram:null", "talk:bram:null", "null:null:lotte", "null:null:bram"]);
  assert.equal(`${story.letter.at}:${story.letter.who}`, "desk:bram");
  for (let n = 1; n <= call.length; n++) { const at = new Story(ground); at.show(call.slice(0, n)); assert.equal(state(at), state(run(call.slice(0, n)).story), `after ${call[n - 1].action}`); }
  assert.equal(more(["lotte", "ring"], ["lotte", "talk"], ["ines", "read"]).story.call.who, null);      // a step without the call ends it
}

// sixty requests at random: every rule above holds, whatever the order
let seed = 42;
const rnd = (n) => (seed = (seed * 48271) % 2147483647) % n;
const actions = ["arrive", "collect", "read", "pass", "search", "web", "ask", "write", "check", "send", "sent", "wait", "hold", "close", "ring", "talk", "hangup"];
for (let k = 0; k < 60; k++)
  run(Array.from({ length: 12 }, () => step([...AGENTS, "owner"][rnd(6)], actions[rnd(actions.length)], { to: [...AGENTS, "owner"][rnd(6)] })), rnd(4) * 3, 1 / 30, k % 2 ? takes : {});

// the camera: with somebody in the easy place, or furniture, it still finds where the head, the hands and the letter are seen
const { Eye } = await import(pathToFileURL(process.argv[4])).catch((e) => { if (e.code !== "ERR_MODULE_NOT_FOUND") throw e; return {}; });      // three.js is only there where the page is built
if (Eye) {
  const { Vector3 } = await import(new URL("frontend/node_modules/three/build/three.module.js", pathToFileURL(process.cwd() + "/")));
  const canvas = { addEventListener() {}, style: {}, hasAttribute: () => true, clientHeight: 900 }, spots = Object.fromEntries(Object.entries({ ...anchors, "cam.home": { x: 0, z: 7.1, y: 1.8, fov: 42, look: [0, 1.2, 0] } }).map(([n, a]) => [n, { y: 0, ...a, at: new Vector3(a.x, a.y ?? 0, a.z), front: new Vector3(Math.sin(a.turn), 0, Math.cos(a.turn)) }]));
  for (const id of AGENTS) { const a = anchors["seat." + id]; for (const [n, x, y, z] of [["letter." + id, 0.27, 0.745, 0.42], ["screen." + id, -0.45, 1, 0.75]]) { const at = new Vector3(a.x + x * Math.cos(a.turn) + z * Math.sin(a.turn), y, a.z - x * Math.sin(a.turn) + z * Math.cos(a.turn)); spots[n] = { x: at.x, y, z: at.z, at, turn: a.turn + Math.PI, front: new Vector3(-Math.sin(a.turn), 0, -Math.cos(a.turn)) }; } }
  const body = (id, x, z, turn, up) => { const head = new Vector3(x, up ? 1.6 : 1.26, z); return { id, up, head, front: new Vector3(Math.sin(turn), 0, Math.cos(turn)), balls: [0, 0.3, 0.6].map((low) => ({ x, y: head.y - low, z, r: 0.2 })), way: [], lane: [], trail: [] }; };
  const cast = Object.fromEntries(AGENTS.map((id) => { const a = anchors["seat." + id]; return [id, body(id, a.x, a.z, a.turn, false)]; }));
  for (const aspect of [1.6, 0.46]) for (const who of AGENTS) {
    const look = (between, people) => { const eye = new Eye(canvas, spots, { between, free: () => true, cut() {}, wake() {} }); eye.aspect = aspect; return [eye, eye.find({ at: "desk", who, what: "read" }, people)]; };
    const [, { best: easy }] = look(() => false, cast), head = cast[who].head, other = AGENTS.find((id) => id !== who), half = easy.eye.clone().lerp(head, 0.5);
    const crowd = { ...cast, [other]: body(other, half.x, half.z, 0, true) }, [eye, { best }] = look(() => false, crowd), bodies = Object.values(crowd);
    assert.ok(eye.past(easy.eye, head, bodies, { of: who, own: true }) < 0.5 && eye.past(best.eye, head, bodies, { of: who, own: true }) > 0.6, `${other} hides ${who}`);
    assert.ok(best.least > 0.6 && best.eye.distanceTo(easy.eye) > 0.4);
    const [seen] = look(() => false, cast), here = () => { const eyes = cast[who].head.clone(); return { ...cast, [who]: { ...cast[who], x: eyes.x, z: eyes.z, turn: 0, speed: 0 } }; }, focus = { at: "desk", who, what: "read" };
    seen.aim(focus, here); seen.update(0.02, aspect, false, here(), { [who]: head });
    const up = head.clone().setY(1.62);
    for (let i = 0; i < 90; i++) seen.update(1 / 60, aspect, false, here(), { [who]: up });
    assert.ok(up.clone().project(seen.camera).y < 0.95, `the frame cuts the head of ${who}, who gets up`);
    const before = seen.now.eye.clone(); seen.aim(focus, here); assert.ok(seen.now.eye.distanceTo(before) < 1e-6 && seen.since > 1, "a view that shows it all is left");
    seen.aim(focus, here, { cut: true }); seen.update(0.02, aspect, false, here(), {}); assert.ok(seen.now.eye.distanceTo(before) > 0.3, "whoever is suddenly elsewhere is seen from the same place");
    assert.ok(look((from) => from.distanceTo(easy.eye) < 0.8, cast)[1].best.eye.distanceTo(easy.eye) >= 0.8, "furniture around a place does not keep the camera off it");
  }
}
console.log(`whole request: ${once.t.toFixed(0)} s late, ${slow.t.toFixed(0)} s as it comes`);
