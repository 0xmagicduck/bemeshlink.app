// The pure part of scanner.js: where the camera stands, what it still has to see, when to press the shutter, which photo is sharp.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const context = vm.createContext({});
vm.runInContext(readFileSync(process.argv[2], "utf8"), context);
const { attitude, view, apart, RINGS, cellOf, empty, wanted, toward, sides, giveUp, wedge, still, wait, advise, crisp, clear, grey, change, rough, moments, fit, spread, free, gone } = context.scanner;
const near = (a, b, e, what = "") => assert.ok(Math.abs(a - b) <= e, `${what} ${a} is not ${b} ± ${e}`);
const same = (a, b, what) => assert.deepEqual(JSON.parse(JSON.stringify(a)), b, what);         // values from another realm

// --- where the camera stands ---
const stands = (alpha, beta, gamma, az, el, what) => { const v = view(attitude(alpha, beta, gamma)); if (az !== null) near(v.az, az, 1e-6, what); near(v.el, el, 1e-6, what); };
stands(0, 90, 0, 180, 0, "upright, looking north: south of the repeater, level with it");
stands(90, 90, 0, 90, 0, "alpha grows anticlockwise: looking west, east of it");
stands(0, 120, 0, 180, -30, "leaning back: below it");
stands(0, 0, 0, null, 90, "flat on a table: above it");
stands(0, 0, -90, null, 0, "the phone on its side");
near(apart({ az: 350, el: 0 }, { az: 10, el: 0 }), 20, 1e-6, "over north");
near(apart({ az: 0, el: 80 }, { az: 180, el: 80 }), 20, 1e-6, "over the top");

// --- the views ---
assert.equal(cellOf({ az: 359.9, el: 0 }), "level:17"); assert.equal(cellOf({ az: -0.1, el: 0 }), "level:17"); assert.equal(cellOf({ az: 360, el: 0 }), "level:0");
for (let el = -90; el <= 90; el++) assert.match(cellOf({ az: 45, el }), /^\w+:\d+$/, `every height has its ring: ${el}`);
assert.equal(wanted("down"), 30); assert.equal(wanted("up"), 24);
const ring = (el, step, from = 0, to = 360) => { const out = []; for (let az = from + step / 2; az < to; az += step) out.push({ az, el }); return out; };
assert.equal(empty([...ring(5, 20), ...ring(40, 30)], "down").length, 0);
assert.equal(empty(ring(5, 20), "down").length, 12); assert.equal(empty(ring(5, 20), "up").length, 24);
assert.equal(sides(ring(5, 20)), 12); assert.equal(sides(ring(5, 10, 0, 270)), 9);
assert.equal(toward({ az: 0, el: 0 }, [...ring(5, 20), ...ring(40, 30)], "down"), null);

// South of the repeater, facing it, east is on one's right
const west = toward({ az: 180, el: 5 }, [...ring(5, 20, 0, 180), ...ring(40, 30)], "down");
assert.ok(west.side > 0 && west.side < 20, `the west is on the left: ${west.side}`);
const east = toward({ az: 180, el: 5 }, [...ring(5, 20, 80, 360), ...ring(40, 30)], "down");
assert.ok(east.side < -90, `only the east is left: ${east.side}`);
assert.ok(toward({ az: 165, el: 5 }, [{ az: 165, el: 5 }], "down").side > 0, "both sides are empty: always the same way round, even if the other is nearer");
const says = (more) => advise({ why: "same", auto: true, begun: true, first: false, place: "down", refused: 0, blank: false, goal: { side: 10, up: 0 }, tour: true, round: true, more: 5, ...more });
assert.equal(says({ goal: west }), "left"); assert.equal(says({ goal: east }), "right");
// and the phone agrees: one step to the left of someone who faces north goes west, and then turns the phone to the right to aim
near(view(attitude(-10, 90, 0)).az, 190, 1e-6, "a step to the left");

// --- somebody who does what the page says goes all the way round, in one direction ---
function walk(place, az, el, { wall = () => false, high = 90 } = {}) {
  const shots = [], said = [];
  let last = -1e9, taps = 0, gave = { wall: null, skipped: [] };
  for (let step = 0; step < 2000; step++) {
    const now = step * 200, here = { az: ((az % 360) + 360) % 360, el }, done = [...shots, ...gave.skipped], goal = toward(here, done, place, gave.wall), round = sides(shots) >= 9, more = 24 - shots.length;
    const fresh = empty(done, place).some((x) => x.cell === cellOf(here)) || !goal && round && more > 0;
    const why = wait({ paused: "", room: 90 - shots.length, now, last, view: here, shots, fresh, still: true });
    if (why === null) { shots.push(here); last = now; continue; }
    const key = advise({ why, auto: true, begun: true, first: false, place, refused: 0, blank: false, goal, tour: true, round, more });
    if (key !== said.at(-1)) said.push(key);
    if (["done", "short", "full"].includes(key)) return { shots, said, taps, views: wanted(place) - empty(shots, place).length };
    const [side, up] = { left: [3, 0], right: [-3, 0], more: [3, 0], higher: [0, 3], back: [0, 3], lower: [0, -3], closer: [0, -3] }[key];
    if (key === "more" && wall(az + side)) az -= 200;          // turns back along the same way
    else if (wall(az + side) || el + up > high) { taps++; gave = giveUp(goal, shots, gave.skipped, place, gave.wall); } else { az += side; el += up; }
  }
  assert.fail(`${place} from ${az}, ${el}: never ends (${said})`);
}
for (const [place, az, el] of [["down", 180, 15], ["down", 0, 40], ["down", 7, 70], ["down", 359, 27.9], ["down", 90, -30], ["up", 180, -30], ["up", 10, -5], ["up", 200, -80]]) {
  const { shots, said, views } = walk(place, az, el);
  assert.equal(views, wanted(place)); assert.equal(sides(shots), 12); assert.ok(shots.length >= 24 && shots.length <= 60, `${shots.length} photos`); assert.ok(said.length <= 7, `changes its mind: ${said}`);
}
const behind = (from, to) => ({ wall: (az) => { const a = ((az % 360) + 360) % 360; return from < to ? a > from && a < to : a > from || a < to; } });
for (const az of [180, 60, 300]) {
  const corner = walk("down", az, 15, behind(320, 40)); assert.ok(corner.taps <= 2, `a wall costs ${corner.taps} taps`); assert.equal(corner.said.at(-1), "done"); assert.ok(sides(corner.shots) >= 9);
  const front = walk("down", az, 15, behind(270, 90)); assert.ok(front.taps <= 3, `a facade costs ${front.taps} taps`); assert.equal(front.said.at(-1), "short", "half a tour is no tour"); assert.ok(front.views < 20, "a view given up is no view");
}
const low = walk("down", 180, 15, { high: 20 }); assert.equal(low.taps, 1, "too high to reach: once"); assert.equal(low.said.at(-1), "done"); assert.equal(low.views, 18);
assert.equal(toward({ az: 100, el: 0 }, [], "down", { az: 109, ahead: 1 }).side < 0, true, "nobody walks through a wall");
near(toward({ az: 100, el: 0 }, ring(5, 20, 0, 100), "down", { az: 109, ahead: 1 }).az, 350, 1e-6, "the nearest by the way that is open");
const closed = giveUp({ az: 75, el: 40, side: -10, up: 0 }, [...ring(5, 20, 80, 320), { az: 100, el: 40 }], [], "down", { az: 329, ahead: 1 }).skipped;
assert.ok(closed.length >= 4 && closed.every(({ az }) => az > 320 || az < 80), "nothing goes beyond the wall");
assert.ok(toward({ az: 100, el: 0 }, [...ring(5, 20, 0, 100), ...ring(5, 20, 220, 360)], "down", { az: 109, ahead: 1 }).side < -220, "the long way round, when it is the only one");

// --- the shutter ---
const calm = Array.from({ length: 20 }, (_, i) => [i * 16, 2]);
assert.ok(still(calm, 304)); assert.ok(!still([...calm.slice(0, 19), [304, 30]], 304)); assert.ok(!still([], 304)); assert.ok(!still(calm, 5000), "a silent sensor is no calm hand");
const shot = { paused: "", room: 9, now: 5000, last: 0, view: { az: 20, el: 0 }, shots: [{ az: 0, el: 0 }], fresh: false, near: false, still: true };
const waits = (more) => wait({ ...shot, ...more });
assert.equal(waits({}), null); assert.equal(waits({ paused: "roll" }), "paused"); assert.equal(waits({ room: 0 }), "full"); assert.equal(waits({ last: 4500 }), "soon");
assert.equal(waits({ view: { az: 8, el: 0 } }), "same"); assert.equal(waits({ view: { az: 8, el: 0 }, fresh: true }), null, "sooner into an empty view"); assert.equal(waits({ view: { az: 7, el: -56 }, shots: [{ az: 0, el: -56 }], fresh: true }), null, "a step round is as good from right below"); assert.equal(waits({ still: false }), "moving");
assert.equal(waits({ view: null }), null); assert.equal(waits({ view: null, near: true }), "same");
assert.equal(says({ why: "paused" }), "paused"); assert.equal(says({ blank: true }), "aim"); assert.equal(says({ refused: 2 }), "dark");
assert.equal(says({ begun: false }), "aim"); assert.equal(says({ begun: false, goal: null, more: 0 }), "aim", "nothing before one has aimed"); assert.equal(says({ first: true }), "first"); assert.equal(says({ first: true, why: "moving" }), "still", "it says when to stop"); assert.equal(says({ first: true, why: null, auto: false }), "ready");
assert.equal(says({ why: "moving" }), "still"); assert.equal(says({ why: null, auto: false }), "ready");
assert.equal(says({ goal: { side: 0, up: 20 } }), "higher"); assert.equal(says({ goal: { side: 0, up: -20 } }), "lower");
assert.equal(says({ goal: { side: 0, up: 20 }, place: "up" }), "back"); assert.equal(says({ goal: { side: 0, up: -20 }, place: "up" }), "closer");
assert.equal(says({ goal: null, round: false, more: -3 }), "short"); assert.equal(says({ goal: null }), "more"); assert.equal(says({ goal: null, more: 0 }), "done"); assert.equal(says({ goal: null, tour: false }), "step"); assert.equal(says({ goal: null, tour: false, more: -1 }), "enough");

// --- sharpness, on a chessboard smeared by a moving hand ---
const N = 128, board = Uint8Array.from({ length: N * N }, (_, i) => (((i % N) >> 4) + ((i / N) >> 4)) % 2 ? 200 : 40);
const smear = (g, long, step) => g.map((_, i) => { let sum = 0; for (let k = 0; k < long; k++) sum += g[Math.min(g.length - 1, i + k * step)]; return sum / long; });
assert.ok(crisp(board, N, N) > 0.85); assert.equal(crisp(new Uint8Array(N * N).fill(90), N, N), null, "nothing to see");
for (const [long, step] of [[6, 1], [6, N], [6, N + 1], [12, 1]]) assert.ok(crisp(smear(board, long, step), N, N) < 0.55, `smeared over ${long}, ${step}`);
assert.ok(clear(0.31, [])); assert.ok(!clear(null, [])); assert.ok(clear(0.5, [0.6, 0.6, 0.7])); assert.ok(!clear(0.4, [0.6, 0.6, 0.7])); assert.ok(clear(0.2, [0.25, null, 0.25, 0.28]), "a soft scene is judged by itself");
same([...grey(new Uint8ClampedArray([255, 255, 255, 255, 0, 0, 0, 255]))], [255, 0]);
near(change([1, 2, 3], [11, 12, 13]), 0, 1e-9, "lighter is not elsewhere"); near(change([0, 0, 90], [90, 0, 0]), 1.5, 1e-9); near(change([0, 0, 9], [9, 0, 0]), 1.5, 1e-9, "the contrast of the scene does not count"); assert.equal(change([5, 5], [5, 5]), 0);

const scene = (dx) => Uint8Array.from({ length: 1024 }, (_, i) => 100 + 2 * (i % 32) + 30 * Math.sin((i % 32 + dx) * Math.PI / 2)), sway = [scene(0), scene(1)];        // a slope, and a texture that moves
assert.equal(rough(sway[0]).length, 64); assert.ok(change(rough(sway[0]), rough(sway[1])) < 0.1 && change(...sway) > 0.5, "a sway is no step");
assert.deepEqual([...rough(Uint8Array.from({ length: 1024 }, (_, i) => (i === 4 * 32 + 9 ? 7 : 0)))].findIndex((v) => v === 7), 8 + 2, "each cell where it is");

// --- import and numbers ---
const film = moments(60, 60); assert.equal(film.length, 60); assert.ok(film[0][0] > 0.4 && film.at(-1).at(-1) < 59.6); assert.equal(moments(0.4, 60).length, 1); assert.equal(moments(600, 12).length, 12);
assert.ok(film.flat().every((t, i, all) => !i || t > all[i - 1]), "forward only: going back costs a seek");
same(fit(4032, 3024, 2048), [2048, 1536]); same(fit(3024, 4032, 2048), [1536, 2048]); same(fit(1920, 1080, 2048), [1920, 1080]);
same(spread([1, 2, 3, 4, 5, 6], 3), [1, 3, 5]); same(spread([1, 2], 3), [1, 2]); same(spread([1, 2], 0), []);
const taken = Array.from({ length: 1000 }, (_, n) => n).filter((n) => n !== 7 && n !== 999); assert.ok([7, 999].includes(free(taken)), "a scan holds numbers from 0 to 999"); assert.ok(new Set(Array.from({ length: 20 }, () => free([]))).size > 5, "two devices seldom take the same");
const mine = [{ n: 0, sent: 10 }, { n: 1, sent: 10 }, { n: 2, sent: 30 }, { n: 3 }];
same(gone(mine, [0], 20).map((p) => p.n), [1], "neither what arrived since the question, nor what waits");

// --- the chart: every cell is a path, from above, on the side where one stands ---
for (const { ring: name, cells } of RINGS) for (let i = 0; i < cells; i++) assert.match(wedge(name, i), /^M[\d. ]+A[^N]+Z$/);
const [x, y] = wedge("level", 4).match(/^M([\d.]+) ([\d.]+)/).slice(1).map(Number);         // azimuth 80 to 100, seen with azimuth 0 at the bottom
assert.ok(x < 40 && y > 90, `clockwise from the bottom: ${x} ${y}`);
console.log("scanner ok");
