// What the office does with the steps of a request (docs/superpowers/specs/2026-12-28-support-team-design.md): who
// stands up, walks, hands the letter over, and how fast. No three.js and no clock here: office.js calls tick(dt) and
// draws what it finds, tests/js/office.mjs runs whole stories under Node.
// A script moves only for a step it was given. When the letter is not where a step needs it, it is carried there.

export const AGENTS = ["lotte", "bram", "ines", "victor", "nora"];
export const REACH = 0.24;                                   // half the width of somebody walking, metres
const DESK = { x: 0.8, near: 0.28, far: 1.06 };              // a desk, seen from its seat (layout.json "work")
const CHAIR = 0.3;
const HURRY = 1.6, STRIDE = 1.5;                             // how much faster than life when steps wait, and legs at most
const LATE = 2.8, LAST = 1.15;                               // seconds the words may be ahead of the picture; the end of a walk that is always seen, metres
// seconds of the gestures played once, when the seat is left, when the hand is on the letter; metres per second of a walk
const LIFE = { stand_up: 1.5, clear: 0.7, sit_down: 1.6, pick: 1.3, picked: 0.65, give: 1.4, given: 0.7, walk: 1.2 };
const COST = { arrive: 3, collect: 13, read: 3, pass: 11, search: 3, web: 3, ask: 6, write: 4, check: 4, send: 9, sent: 3, wait: 1, hold: 11, close: 2, ring: 2, talk: 4, hangup: 4 };
const LEAST = { read: 3, search: 2.8, web: 2.8, ask: 0, write: 3.6, check: 3.6 };        // seconds an act is seen before the next one
const CLIP = { read: "read_sit", search: "type", web: "type", ask: "sit", write: "write", check: "write" };
const TURN = 4.2;                                            // rad/s

const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a));
const apart = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);

/** The free floor: the walkways of the room and the ways from them to every place somebody stands at.
    anchors: {name: {x, z, turn}}, turn in radians about y, 0 faces +z; links: {"1": ["2", ...]} between way.<n>. */
export function floor(anchors, links) {
  const desks = AGENTS.map((id) => anchors["seat." + id]).filter(Boolean);
  const inside = (seat, p) => {
    const dx = p.x - seat.x, dz = p.z - seat.z, c = Math.cos(seat.turn), s = Math.sin(seat.turn);
    return { x: dx * c - dz * s, z: dx * s + dz * c };
  };
  /** Whether somebody can walk straight from a to b without touching a desk. */
  const clear = (a, b, margin = REACH) => desks.every((seat) => {
    const p = inside(seat, a), q = inside(seat, b);
    let from = 0, to = 1;
    for (const [at, end, low, high] of [[p.x, q.x, -DESK.x - margin, DESK.x + margin], [p.z, q.z, DESK.near - margin, DESK.far + margin]]) {
      const d = end - at;
      if (Math.abs(d) < 1e-9) { if (at < low || at > high) return true; continue; }
      const t = [(low - at) / d, (high - at) / d].sort((x, y) => x - y);
      from = Math.max(from, t[0]); to = Math.min(to, t[1]);
      if (from >= to) return true;
    }
    return false;
  });
  const ways = Object.keys(links).filter((n) => anchors["way." + n]).map((n) => "way." + n);
  const near = Object.fromEntries(ways.map((n) => [n, links[n.slice(4)].map((k) => "way." + k).filter((k) => anchors[k])]));
  for (const n of ways) for (const k of near[n]) if (!near[k].includes(n)) near[k].push(n);
  const doors = (name) => {                                  // the two nearest walkways one can reach straight
    const at = anchors[name], sorted = [...ways].sort((a, b) => apart(at, anchors[a]) - apart(at, anchors[b]));
    for (const margin of [REACH, 0.12, 0]) { const free = sorted.filter((n) => clear(at, anchors[n], margin)); if (free.length) return free.slice(0, 2); }
    return sorted.slice(0, 1);
  };
  /** The points from one place to another, both included: Dijkstra over the walkways. */
  function route(from, to) {
    const start = from.startsWith("seat.") ? "stand." + from.slice(5) : from, goal = to.startsWith("seat.") ? "stand." + to.slice(5) : to;
    const last = new Set(doors(goal)), far = { [start]: 0 }, back = {}, open = new Set([start]);
    while (open.size) {
      const n = [...open].reduce((a, b) => (far[a] <= far[b] ? a : b));
      if (n === goal) break;
      open.delete(n);
      for (const k of [...(n === start ? doors(start) : near[n]), ...(last.has(n) ? [goal] : [])]) {
        const d = far[n] + apart(anchors[n], anchors[k]);
        if (!(d >= far[k])) { far[k] = d; back[k] = n; open.add(k); }
      }
    }
    const names = [goal];
    while (names[0] !== start && back[names[0]]) names.unshift(back[names[0]]);
    if (start !== from) names.unshift(from);
    if (goal !== to) names.push(to);
    return names.map((n) => anchors[n]);
  }
  /** How far a point is from the nearest desk. */
  const gap = (p) => Math.min(...desks.map((seat) => { const l = inside(seat, p); return Math.hypot(Math.max(0, Math.abs(l.x) - DESK.x), Math.max(0, DESK.near - l.z, l.z - DESK.far)); }));
  /** A point moved out of the desks and of the chairs somebody sits on. */
  function aside(p) {
    let { x, z } = p;
    for (const seat of desks) {
      const d = Math.hypot(x - seat.x, z - seat.z) || 1, r = CHAIR + REACH;
      if (d < r) { x = seat.x + (x - seat.x) * r / d; z = seat.z + (z - seat.z) * r / d; }
    }
    for (const seat of desks) {
      const l = inside(seat, { x, z }), c = Math.cos(seat.turn), s = Math.sin(seat.turn);
      let dx = l.x - Math.max(-DESK.x, Math.min(DESK.x, l.x)), dz = l.z - Math.max(DESK.near, Math.min(DESK.far, l.z));
      const d = Math.hypot(dx, dz);
      if (d >= REACH) continue;
      if (d < 1e-6) { dx = 0; dz = l.z > (DESK.near + DESK.far) / 2 ? DESK.far + REACH - l.z : DESK.near - REACH - l.z; }      // on the desk itself: out by the nearer long side
      else { dx *= REACH / d - 1; dz *= REACH / d - 1; }
      x += dx * c + dz * s; z += dz * c - dx * s;
    }
    return { x, z };
  }
  /** The same way with its corners rounded and kept off the furniture, as points about 8 cm apart, each with the distance walked. */
  function path(from, to) {
    const points = route(from, to), out = [{ x: points[0].x, z: points[0].z }];
    const along = (a, b, d) => { const l = apart(a, b) || 1; return { x: a.x + (b.x - a.x) * d / l, z: a.z + (b.z - a.z) * d / l }; };
    for (let i = 1; i < points.length; i++) {
      const b = points[i], a = out.at(-1), c = points[i + 1];
      const r = c ? Math.min(0.55, apart(points[i - 1], b) * 0.45, apart(b, c) * 0.45) : 0;
      const p = r ? along(b, a, Math.min(r, apart(a, b))) : b, steps = Math.max(1, Math.round(apart(a, p) / 0.08));
      for (let k = 1; k <= steps; k++) out.push({ x: a.x + (p.x - a.x) * k / steps, z: a.z + (p.z - a.z) * k / steps });
      if (r) { const q = along(b, c, r); for (let k = 1; k <= 8; k++) { const t = k / 8, u = 1 - t; out.push({ x: u * u * p.x + 2 * u * t * b.x + t * t * q.x, z: u * u * p.z + 2 * u * t * b.z + t * t * q.z }); } }
    }
    const free = out.map(aside), ends = [points[0], points.at(-1)];
    out.forEach((p, i) => {                                  // at both ends one is meant to be close: a chair, a desk
      const w = Math.min(1, Math.max(0, Math.min(...ends.map((e) => apart(e, p))) / 0.5 - 0.6)), f = free[i];
      p.x += (f.x - p.x) * w; p.z += (f.z - p.z) * w;
    });
    for (let k = 0; k < 6; k++) for (let i = 1; i < out.length - 1; i++) { out[i].x += (out[i - 1].x + out[i + 1].x - 2 * out[i].x) / 4; out[i].z += (out[i - 1].z + out[i + 1].z - 2 * out[i].z) / 4; }
    let far = 0;
    out.forEach((p, i) => { if (i) far += apart(p, out[i - 1]); p.s = far; });
    return out;
  }
  return { anchors, clear, gap, path };
}

/** The office at one moment, and the scripts that move it. office.js reads:
    people[id] {x, z, turn, clip, once, since, speed, up, chair, task, look, talk, nod, flash, way, left}, letter {at, who, since}, bird {at, from,
    t, sing}, call {who, at, off, since}, focus, and cut: somebody is suddenly elsewhere, which only a new view may show. It says in viewed how long the view lasts. */
export class Story {
  /** takes: {agent: what differs from LIFE for this person}. */
  constructor(ground, takes = {}) {
    this.ground = ground;
    this.takes = Object.fromEntries(AGENTS.map((id) => [id, { ...LIFE, ...takes[id] }]));
    this.reset();
  }
  reset() {
    this.people = Object.fromEntries(AGENTS.map((id) => {
      const { x, z, turn } = this.ground.anchors["seat." + id];
      return [id, { id, x, z, turn, place: "seat." + id, clip: "sit", once: false, since: 0, speed: 0, up: false, away: false, chair: 0, left: 0, way: null, task: null, look: null, talk: 0, nod: 0, flash: 0 }];
    }));
    this.letter = { at: null, who: null, since: 1e9 };     // at: null, "in", "hand", "desk", "out" or "tray"
    this.bird = { at: "perch", from: null, t: 0, long: 1, sing: false };
    this.call = { who: null, at: null, off: false, since: 0 };       // at: "ring" or "talk"; off: the handset is in the hand
    Object.assign(this, { queue: [], main: null, side: [], rate: 1, dt: 0, lit: false, focus: null, step: null, last: 0, tempo: 0, clock: 0, came: new WeakMap(), cut: false, viewed: 99 });
    this.onStep = this.onEnd = null;
  }
  /** One more step. A step already played (a stream that starts again) is ignored. */
  push(step) {
    if (!Object.hasOwn(COST, step?.action ?? "") || (step.id && step.id <= this.last)) return false;
    this.last = step.id || this.last;
    this.queue.push(step); this.came.set(step, this.clock);
    return true;
  }
  /** The office after these steps, at once: the scripts run without the time. */
  show(steps) {
    const was = this.where();
    this.reset();
    steps.forEach((s) => this.push(s));
    this.finish(0, was);
  }
  /** Where everything is, to know whether it is elsewhere later. */
  where() { return JSON.stringify([this.letter.at, this.letter.who, this.bird.at, !this.bird.from, AGENTS.map((id) => { const { x, z, up } = this.people[id]; return [x, z, up]; })]); }
  /** keep: how many of the last steps are left to be played. */
  finish(keep = 0, was = this.where()) {
    for (let i = 0; (this.main || this.side.length || this.queue.length > keep) && i < 1e5; i++) this.go(1e6, keep);
    this.cut = false;
    if (this.where() !== was) this.leap();
    for (const p of Object.values(this.people)) p.since = 1;              // the scripts ran in no time: what lasts begins now
    this.call.since = 0;
    const f = this.focus;                                   // and whoever walked is at the desk again
    if (f?.at === "hand" || f?.at === "walk") this.focus = { at: "desk", who: f.to, what: "read" }; else if (f && f.at !== "desk") this.focus = { at: f.at };
  }
  get moving() { return !!(this.main || this.side.length || this.queue.length); }
  /** Seconds of gestures that wait, at the speed of life. */
  get late() { return this.queue.reduce((sum, s) => sum + COST[s.action], 0); }
  /** Seconds of the clock since the words went on without the picture. A replay speaks when the picture does. */
  get behind() { return this.tempo || !this.queue.length ? 0 : this.clock - this.came.get(this.queue[0]); }
  /** Whether what is left to do here, in seconds of the story, would keep the next step waiting too long. */
  short(rest) { return this.queue.length > 0 && !this.tempo && (this.cut || this.viewed > 1) && rest > (LATE - this.behind) * this.rate; }
  tick(dt) {
    this.clock += dt;
    const f = this.focus, there = f?.at === "hand" || (f?.at === "walk" && this.people[f.who].left <= LAST);      // a letter about to change hands is seen to
    if (this.behind > LATE + (there ? 0.8 : 0) && this.viewed > 1) this.skip();
    this.rate += ((this.tempo || (this.queue.length ? HURRY : 1)) - this.rate) * (1 - Math.exp(-dt * 1.2));
    this.go(dt * this.rate);
  }
  go(dt, keep = 0) {
    this.life(dt);
    if (!this.main && this.queue.length > keep) {
      this.step = this.queue.shift();
      this.main = this.script(this.step);
      this.onStep?.(this.step);
    }
    if (this.main?.next().done) this.main = null;
    if (!this.moving && this.onEnd) { const done = this.onEnd; this.onEnd = null; done(); }
  }
  /** Everything but the step that is played. */
  life(dt) {
    this.dt = dt;
    this.letter.since += this.dt;
    for (const p of Object.values(this.people)) {
      p.since += this.dt;
      for (const lasts of ["talk", "nod", "flash"]) p[lasts] = Math.max(0, p[lasts] - this.dt);
      p.chair += Math.max(-this.dt * 1.1, Math.min(this.dt * 1.1, (p.away ? 1 : 0) - p.chair));
    }
    this.call.since += this.dt;
    if (this.call.at === "talk" && this.call.since % 7 < 4) this.people[this.call.who].talk ||= 0.3;        // on the phone one speaks, then listens
    if (this.bird.from) { this.bird.t += this.dt / this.bird.long; if (this.bird.t >= 1) this.bird.from = null; }
    this.side = this.side.filter((script) => !script.next().done);
  }
  /** The words are too far ahead: only the newest step is played, with the letter that came for it; the others are done. */
  skip() {
    const last = this.queue.at(-1), pass = this.queue.at(-2);
    this.finish(pass?.action === "pass" && pass.to === last.agent && this.came.get(last) - this.came.get(pass) < 1 ? 2 : 1);
  }
  /** Behind a cut of the picture, whoever was on the way somewhere is there. */
  leap() {
    const { dt } = this;
    do this.life(1e6); while (this.side.length);
    this.dt = dt; if (this.queue.length) this.rate = HURRY; this.cut = true; this.viewed = 0;
  }

  // ---------------------------------------------------------------- gestures
  *pause(s) { for (let t = 0; t < s; t += this.dt) yield; }
  /** A pause that is only there to be seen: cut short when the next step waits. */
  *stay(s, least = 0.8) { for (let t = 0; t < s && !(t > least && this.behind > LATE - 1.2); t += this.dt) yield; }
  play(p, clip, once = false) { if (p.clip !== clip) Object.assign(p, { clip, once, since: 0 }); }
  move(at, who = null) { this.letter = { at, who, since: 0 }; }
  /** What is watched from now on: somebody, on their way to a place. */
  leads(p, to, place) { this.focus = { at: "walk", who: p.id, to }; p.way = this.ground.path(p.place, place); p.left = p.way.at(-1).s; }
  /** Stands up. One person at a time is on their feet, so nobody ever walks into somebody. rest: seconds of what has to follow. */
  *rise(p, rest) {
    while (AGENTS.some((id) => this.people[id].up)) { if (this.short(rest)) this.leap(); yield; }
    const { stand_up: long, clear } = this.takes[p.id];
    Object.assign(p, { up: true, task: null, look: null });
    this.play(p, "stand_up", true);
    if (this.letter.at === "desk" && this.letter.who === p.id) this.move("hand", p.id);      // drawn along the desk while they lean on it
    for (let t = 0; t < long && !((t > 0.5 || this.cut) && this.short(rest + long - t)); t += this.dt) { p.away ||= t > clear - 0.35; yield; }      // the chair rolls back as they leave it
    p.away = true;
  }
  /** Sits down; a letter in the hand goes down on the desk with it, then is pushed to its place. */
  *sit(p) {
    this.play(p, "sit_down", true);
    p.away = false;
    yield* this.pause(this.takes[p.id].sit_down);
    p.up = false;
    if (this.letter.at !== "hand" || this.letter.who !== p.id) return this.play(p, "sit");
    this.play(p, "read_sit"); this.move("desk", p.id);
  }
  /** rest: seconds of what has to follow; when that is too long for the steps that wait, only the end of the walk is seen. */
  *walk(p, to, rest = -99) {
    const way = this.ground.path(p.place, to), end = this.ground.anchors[to], long = way.at(-1).s, pace = this.takes[p.id].walk, carries = this.letter.at === "hand" && this.letter.who === p.id;
    let s = 0, i = 0;
    p.left = long; p.way = way;
    const at = (d) => {
      let k = i;
      while (k < way.length - 2 && way[k + 1].s < d) k++;
      const a = way[k], b = way[k + 1], t = Math.max(0, Math.min(1, (d - a.s) / (b.s - a.s || 1)));
      return { x: a.x + (b.x - a.x) * t, z: a.z + (b.z - a.z) * t, k };
    };
    this.play(p, carries ? "walk_carry" : "walk");
    while (s < long - 0.005) {
      if (long - s > LAST + 0.4 && this.short((long - s) / pace + rest)) {
        s = long - LAST; p.left = LAST; this.leap();
        const here = at(s), next = at(s + 0.1);
        i = here.k; Object.assign(p, { x: here.x, z: here.z, turn: Math.atan2(next.x - here.x, next.z - here.z), speed: pace });
      }
      yield;
      p.left = long - s;
      const ahead = at(Math.min(long, s + 0.3)), off = wrap(Math.atan2(ahead.x - p.x, ahead.z - p.z) - p.turn), left = long - s;
      const goal = left < 0.32 ? wrap(end.turn - p.turn) : off;
      p.turn += Math.max(-TURN * this.dt, Math.min(TURN * this.dt, goal * Math.min(1, this.dt * 9)));
      const top = pace * Math.min(1, STRIDE / this.rate) * Math.max(0.12, Math.cos(Math.min(1.5, Math.abs(off)))) * Math.min(1, 0.25 + left / 0.5);
      p.speed += Math.max(-3.2 * this.dt, Math.min(2.4 * this.dt, top - p.speed));
      s = Math.min(long, s + p.speed * this.dt);
      const here = at(s);
      i = here.k; p.x = here.x; p.z = here.z;
    }
    p.speed = p.left = 0; p.way = null; p.place = to; p.x = end.x; p.z = end.z;
    this.play(p, carries ? "read_stand" : "idle");
    while (Math.abs(wrap(end.turn - p.turn)) > 0.02) { yield; const d = wrap(end.turn - p.turn); p.turn += Math.sign(d) * Math.min(Math.abs(d), TURN * 0.7 * this.dt); }
    p.turn = end.turn;
  }
  *home(p, rest) { yield* this.walk(p, "seat." + p.id, rest); yield* this.sit(p); p.look = null; }
  *take(p) {
    const { pick: long, picked } = this.takes[p.id];
    this.play(p, "pick", true);
    yield* this.pause(picked);
    this.move("hand", p.id);
    yield* this.pause(long - picked);
  }
  *lay(p, at, who = null) {
    const { give: long, given } = this.takes[p.id];
    this.play(p, "give", true);
    yield* this.pause(given);
    this.move(at, who);
    if (who) this.play(this.people[who], "read_sit");        // whose hand comes to where the letter lands
    yield* this.stay(long - given, 0.35);
  }
  /** From hand to hand: the two gestures begin so that both hands are there at once; then the one who receives lays it down. */
  *hand(p, other) {
    const { give: long, given } = this.takes[p.id], { receive, received, laid } = this.takes[other.id], early = received - given;
    if (early > 0) { this.play(other, "receive", true); yield* this.pause(early); }
    this.play(p, "give", true);
    if (early <= 0) { yield* this.pause(-early); this.play(other, "receive", true); }
    yield* this.pause(Math.min(given, received));
    this.move("hand", other.id);
    this.side.push(this.settle(other, laid - received, receive - laid));
    yield* this.stay(Math.max(long - given, laid - received), 0.35);
  }
  *settle(p, down, rest) { yield* this.pause(down); this.move("desk", p.id); yield* this.pause(rest); if (p.clip === "receive") this.play(p, "sit"); }
  *fall() { this.lit = false; this.focus = { at: "mailbox" }; this.move("in"); yield* this.stay(1.9); }
  *fly(to) {
    while (this.bird.from) yield;
    const { anchors } = this.ground, a = anchors[this.bird.at === "perch" ? "perch" : "perch." + this.bird.at], b = anchors[to === "perch" ? "perch" : "perch." + to];
    this.bird = { at: to, from: this.bird.at, t: 0, long: 1.1 + (a && b ? apart(a, b) : 2) / 2.6, sing: false };
    while (this.bird.from) yield;
  }

  // ---------------------------------------------------------------- where the letter goes
  /** Whoever has the letter carries it to a place: a colleague's desk, "out" or "tray". Then goes back to work. */
  *carry(p, to, say) {
    const other = this.people[to], spot = other ? "visit." + to : to === "out" ? "stand.out" : "stand.owner";
    this.leads(p, to, spot);
    const { walk: pace, give } = this.takes[p.id], rest = give + 0.8;
    if (!p.up) yield* this.rise(p, p.left / pace + rest);
    if (other) { p.look = to; other.look = p.id; }
    yield* this.walk(p, spot, rest);
    if (other) { this.focus = { at: "hand", who: p.id, to }; if (say) p.talk = Math.min(3.2, 1 + say.length / 40); other.nod = 1.1; }
    else this.focus = { at: to, who: p.id };
    if (other && this.takes[to].receive) yield* this.hand(p, other); else yield* this.lay(p, other ? "desk" : to, other ? to : null);
    if (other) { yield* this.stay(p.talk); other.look = "letter"; }
    p.look = null;
    this.side.push(this.home(p));
  }
  /** Goes to the letterbox or to the owner's tray and takes the letter. */
  *gather(p) {
    if (!["in", "tray"].includes(this.letter.at)) yield* this.fall();
    const from = this.letter.at, spot = from === "in" ? "stand.mailbox" : "stand.owner";
    const { walk: pace, pick, sit_down } = this.takes[p.id], back = this.ground.path(spot, "seat." + p.id).at(-1).s / pace + sit_down;
    while (AGENTS.some((id) => this.people[id].up)) { if (this.short(2 * back)) this.leap(); yield; }
    this.leads(p, from, spot);
    this.play(p, "sit"); p.look = "letter";
    yield* this.stay(0.7);                                  // notices it, then gets up
    yield* this.rise(p, p.left / pace + pick + back);
    p.look = "letter";
    yield* this.walk(p, spot, pick + back);
    this.focus = { at: from === "in" ? "mailbox" : "tray", who: p.id };
    yield* this.take(p);
    p.look = null;
  }
  /** The letter on this desk, whatever it takes. */
  *bring(p) {
    while (this.letter.at === "hand" && this.letter.who === p.id && !p.up) yield;      // on its way down to the desk
    const { at, who } = this.letter;
    if (at === "desk" && who === p.id) { while (p.up) yield; return; }
    if (at === "desk") { yield* this.carry(this.people[who], p.id); return; }
    yield* this.gather(p);
    this.leads(p, p.id, "seat." + p.id);
    yield* this.home(p, this.takes[p.id].sit_down);
    yield* this.pause(0.5);
  }

  // ---------------------------------------------------------------- the telephone
  *ring(p) {
    while (p.up) yield;
    this.call = { who: p.id, at: "ring", off: false, since: 0 };
    this.focus = { at: "desk", who: p.id, what: "phone" }; p.look = "phone";
    yield* this.pause(1.7);
  }
  *answer(p) {
    const { call_up: long = 0.8, lifted = 0.4 } = this.takes[p.id];
    this.play(p, "call_up", true);
    yield* this.pause(lifted);
    Object.assign(this.call, { at: "talk", off: true, since: 0 }); p.look = null;
    yield* this.pause(long - lifted);
    this.play(p, "call");
  }
  *rest() {
    const p = this.people[this.call.who], { call_down: long = 0.8, rested = 0.4 } = this.takes[p.id];
    if (this.call.at === "talk") {
      this.play(p, "call_down", true); p.look = "phone";
      yield* this.pause(rested);
      this.call.off = false;
      yield* this.pause(long - rested);
    }
    this.call = { who: null, at: null, off: false, since: 0 };
    this.play(p, "sit"); p.talk = 0; p.look = null;
  }

  // ---------------------------------------------------------------- one step
  *script(step) {
    const p = this.people[step.agent], { action } = step;
    if (this.bird.at !== "perch" && action !== "ask") this.side.push(this.fly("perch"));
    for (const other of Object.values(this.people)) if (other.task && (other !== p || !CLIP[action])) { other.task = other.look = null; if (!other.up && other.id !== this.call.who) this.play(other, "sit"); }
    if (this.call.who && !["ring", "talk", "ask", "search", "wait", "hangup"].includes(action)) yield* this.rest();
    if (action === "arrive") {
      if (this.letter.at) { this.move(null); yield* this.pause(0.6); }
      if (!this.focus) yield* this.stay(1.4);               // the room, before what happens in it
      yield* this.fall();
    } else if (action === "collect") {
      const who = p || this.people.lotte;
      if (this.letter.at !== "in") yield* this.fall();
      yield* this.bring(who);
    } else if (CLIP[action] && p) {
      if (this.call.who) while (p.up) yield; else yield* this.bring(p);      // on the phone there is no letter yet
      while (p.clip === "receive") yield;
      this.focus = { at: "desk", who: p.id, what: action };
      p.task = { what: action, tool: step.what || "", data: false };
      if (this.call.who !== p.id) this.play(p, CLIP[action]);
      p.look = action === "ask" ? "bird" : CLIP[action] === "type" ? "screen" : "letter";
      if (action === "ask") {                                // it comes, it sings, and what it sang is on the screen
        if (this.bird.at !== p.id) yield* this.fly(p.id);
        this.bird.sing = true;
        yield* this.stay(1.8);
        p.task.data = true; p.flash = 1.4; p.look = "screen";
        yield* this.stay(1.5);
        p.look = "bird"; p.nod = 1.1;
        yield* this.stay(1);
      }
      yield* this.stay(LEAST[action]);
    } else if (action === "ring" && p) {
      if (this.call.who) yield* this.rest();
      yield* this.ring(p);
    } else if (action === "talk" && p) {                     // by somebody else, the call goes to them
      if (this.call.who && this.call.who !== p.id) yield* this.rest();
      if (!this.call.who) yield* this.ring(p);
      if (this.call.at !== "talk") yield* this.answer(p);
      yield* this.pause(2);
    } else if (action === "hangup") {                        // what was said is a letter now, on Lotte's desk
      if (this.call.who) yield* this.rest();
      if (this.letter.at) { this.move(null); yield* this.pause(0.6); }
      while (this.people.lotte.up) yield;
      this.focus = { at: "desk", who: "lotte", what: "letter" };
      this.move("desk", "lotte"); this.people.lotte.look = "letter";
      yield* this.pause(1.6);
    } else if (action === "pass" && step.to !== step.agent) {
      const to = step.to === "owner" ? "tray" : step.to;
      if (p && (to === "tray" || this.people[to])) { yield* this.bring(p); yield* this.carry(p, to, step.say); }
    } else if (action === "hold") {
      yield* this.reach("tray", p);
      yield* this.pause(2.6); this.focus = null;            // it may wait there for hours: the room is worth more than a tray
    } else if (action === "send" || action === "sent") {
      yield* this.reach("out", p);
      if (action === "sent") { this.lit = true; this.focus = { at: "out" }; yield* this.pause(2.6); this.focus = null; }
    } else if (action === "close") {
      this.lit = false; this.focus = null;
      if (this.letter.at) { this.move(null); yield* this.pause(0.8); }
    } else if (action === "wait") {
      this.focus = this.letter.at === "in" ? { at: "mailbox" } : null;
      yield* this.pause(0.8);
    }
  }
  /** The letter to the outbox or to the owner's tray, by the one who has it. What the owner takes or posts, nobody walks with. */
  *reach(to, p) {
    if (this.letter.at === to) return;
    if (!p && (to === "out" || this.letter.at !== "desk")) {
      if (this.letter.at) { this.move(null); yield* this.pause(0.6); }
      this.focus = { at: to };
      this.move(to);
      yield* this.pause(1);
      return;
    }
    const who = this.letter.at === "desk" ? this.people[this.letter.who] : p;
    if (this.letter.at !== "desk") yield* this.gather(who);
    yield* this.carry(who, to);
  }
}
