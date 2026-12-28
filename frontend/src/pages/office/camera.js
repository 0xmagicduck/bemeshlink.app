// The eye: follows the letter as a film would. For each moment it tries some hundreds of places in the room and takes the one
// that shows what counts (heads, hands, the letter), with nobody in front; it stays where it is as long as that will do.
// The visitor may look around and come nearer, and it comes back.
import { PerspectiveCamera, Vector3 } from "three";
import { smooth } from "./room.js";

const RAD = Math.PI / 180, clamp = (v, low, high) => Math.max(low, Math.min(high, v));
const v = new Vector3(), side = new Vector3(), UP = new Vector3(0, 1, 0);
const HOLD = 2.2, QUICK = 1.6, BACK = 7;                                // seconds a view lasts at least; metres a view slides when there is no time; seconds before the visitor's own view is given back
const STILL = 4 / 3, OPENING = 5;                            // the picture shown before the scene (office-still-*.webp): width over height; seconds to leave its frame
const OPEN = 3.9, CEILING = 3.4;                             // where floor and ceiling stop, in front of the first view

export class Eye {
  /** anchors: the room's; between(a, b, short): whether furniture stands between two points, but for the last metres; free(p):
      whether there is room for an eye; cut(): the next picture is another view. */
  constructor(canvas, anchors, { between, free, cut, wake }) {
    Object.assign(this, { canvas, anchors, between, clear: free, cut, camera: new PerspectiveCamera(38, 1, 0.12, 60), free: { yaw: 0, pitch: 0, near: 0 }, goal: { yaw: 0, pitch: 0, near: 0 }, touched: -99, time: 0, since: 99, pointers: new Map() });
    this.from = null; this.moving = 1; this.long = 1.7; this.key = ""; this.aspect = 1; this.opening = this.tilt = 0; this.lost = 0; this.track = new Vector3();
    this.shot = this.named("home");
    this.now = { eye: this.shot.eye.clone(), look: this.shot.look.clone(), wide: this.shot.wide };
    const stop = new AbortController(), on = (name, does, options) => canvas.addEventListener(name, does, { signal: stop.signal, ...options });
    this.close = () => stop.abort();
    const touch = () => { this.touched = this.time; wake(); };
    const turn = (x, y) => { const m = this.shot.kind === "home" ? 0.8 : 1; this.goal.yaw = clamp(this.goal.yaw + x, -0.6 * m, 0.6 * m); this.goal.pitch = clamp(this.goal.pitch + y, -0.28 * m, 0.26 * m); touch(); };
    const nearer = (d) => { const was = this.goal.near; this.goal.near = clamp(was + d, 0, 1); touch(); return was !== this.goal.near; };
    on("pointerdown", (e) => { this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY }); canvas.setPointerCapture(e.pointerId); });
    on("pointermove", (e) => {
      const p = this.pointers.get(e.pointerId);
      if (!p) return;
      const others = [...this.pointers.entries()].filter(([id]) => id !== e.pointerId).map((x) => x[1]), wide = this.camera.fov * RAD / canvas.clientHeight;
      if (others.length) { const d = (x, y) => Math.hypot(x - others[0].x, y - others[0].y); nearer((d(e.clientX, e.clientY) - d(p.x, p.y)) / 220); }
      else turn((e.clientX - p.x) * wide * 1.2, (e.clientY - p.y) * wide * 1.2);
      p.x = e.clientX; p.y = e.clientY;
    });
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) on(name, (e) => this.pointers.delete(e.pointerId));
    // the page keeps its wheel: it brings the eye nearer once the scene has the focus (a click, a tab), or as a pinch does
    on("wheel", (e) => { if ((e.ctrlKey || document.activeElement === canvas) && nearer(-e.deltaY * (e.ctrlKey ? 0.012 : 0.0016) * (e.deltaMode ? 24 : 1))) e.preventDefault(); }, { passive: false });
    on("keydown", (e) => {
      const does = { ArrowLeft: () => turn(0.09, 0), ArrowRight: () => turn(-0.09, 0), ArrowUp: () => turn(0, 0.06), ArrowDown: () => turn(0, -0.06), "+": () => nearer(0.18), "=": () => nearer(0.18), "-": () => nearer(-0.18), Escape: () => { this.touched = -99; wake(); } }[e.key];
      if (!does || e.altKey || e.ctrlKey || e.metaKey) return;
      does(); if (e.key !== "Escape") e.preventDefault();
    });
    canvas.style.touchAction = "pan-y";                      // one finger up or down still scrolls the page
    if (!canvas.hasAttribute("tabindex")) canvas.tabIndex = 0;
  }

  // ---------------------------------------------------------------- what a moment has to show
  /** A camera of the room itself. */
  named(name) {
    const a = this.anchors["cam." + name];
    return { eye: a.at.clone(), look: new Vector3(...a.look), wide: a.fov, least: name === "home" ? 55 : 25, kind: name };
  }
  /** What the picture must hold: {at, w: how much it counts, r: the room it needs around it, short: the last metres that never hide
      it, front: where it faces, from and to: how squarely it is seen when it counts for nothing and in full, of: whose it is,
      own: that person does not hide it, must: the picture is lost without it}, and the metres the picture is high and wide. */
  aims({ at, who, to, what }, cast) {
    const { anchors } = this, spot = (name, up = 0) => anchors[name].at.clone().addScaledVector(UP, up), ahead = (a) => new Vector3(Math.sin(a.turn), 0, Math.cos(a.turn));
    const head = (id, w, from = -0.2, till = 0.5) => ({ at: cast[id].head, w, r: 0.22, short: 0.14, front: cast[id].front, from, to: till, of: id, own: true, must: true });
    const paper = (id, w) => ({ at: spot("letter." + id, 0.02), w, r: 0.15, short: 0.07, front: UP, from: 0.12, to: 0.4, of: id, must: true });
    const over = (id, x, y, z) => { const a = anchors["seat." + id], c = Math.cos(a.turn), s = Math.sin(a.turn); return new Vector3(a.x + x * c + z * s, y, a.z - x * s + z * c); };
    if (at === "desk") {
      const hands = { at: over(who, 0, 0.8, 0.42), w: 0.8, r: 0.16, short: 0.12, of: who }, screen = anchors["screen." + who], bird = anchors["perch." + who];
      const shines = (w, r, from, till) => ({ at: screen.at.clone().addScaledVector(screen.front, 0.03), w, r, short: 0.07, front: screen.front, from, to: till, of: who });
      const lies = (w) => ({ ...paper(who, w), must: false });                                             // the letter waits beside the keyboard
      if (what === "search" || what === "web") return { high: 0.95, wide: 1.1, aims: [head(who, 2.2, -0.55, 0.1), { ...shines(3, 0.26, 0.2, 0.6), must: true }, hands, lies(1.2)] };
      if (what === "ask") return { high: 1, wide: 1, aims: [head(who, 3, -0.2, 0.35), { at: spot("perch." + who, 0.1), w: 3, r: 0.17, short: 0.07, must: true }, shines(1.4, 0.2, 0, 0.4), lies(0.6)] };
      if (what === "phone") return { high: 1, wide: 1.05, aims: [head(who, 3), { at: spot("phone." + who, 0.06), w: 2, r: 0.15, short: 0.08, of: who }, hands] };
      return { high: 1.1, wide: 0.95, aims: [head(who, 3), paper(who, 2.6), hands] };
    }
    if (at === "hand") {
      const giver = cast[who], taker = cast[to], middle = giver.head.clone().addScaledVector(giver.front, 0.5).setY(1.1);
      return { high: 1.45, wide: 1.3, aims: [head(to, 2.6, -0.35, 0.25), head(who, 2.4, -0.45, 0.2), { at: middle, w: 3.4, r: 0.16, short: 0.12, of: who, must: true }, { ...paper(to, 3), must: false, front: null }, { at: over(to, 0, 0.95, 0.3), w: 2, r: 0.2, short: 0.12, of: to }, { at: taker.head.clone().lerp(giver.head, 0.5).setY(1.2), w: 0, r: 0.1 }] };
    }
    if (at === "walk") {
      const p = cast[who], aims = p.way.map((q, i, all) => ({ at: new Vector3(q.x, 1.32, q.z), w: 1, r: 0.4, short: 0.3, front: new Vector3(q.x - (all[i - 1] ?? q).x, 0, q.z - (all[i - 1] ?? q).z).normalize(), from: -0.9, to: 0.3, of: who, own: true }));
      if (!p.up) aims.unshift({ ...head(who, 1), must: false });
      if (cast[to] && to !== who) aims.push({ ...head(to, 1.2, -0.5, 0.2), must: false }); else if (anchors[BOX[to]]) aims.push({ at: spot(BOX[to]), w: 1.6, r: 0.25, short: 0.16 });
      return { high: 2.2, wide: 1.5, aims, walks: true };
    }
    const box = { at: spot(BOX[at]), w: 3, r: 0.3, short: 0.18, front: anchors[BOX[at]].front, from: 0.1, to: 0.45, must: true };
    if (!cast[who]) return { high: 1.5, wide: 1.2, aims: [box, ...(at === "mailbox" && !cast.lotte.up ? [{ ...head("lotte", 1.2), must: false }] : [])] };      // a letter for her
    const hand = cast[who].head.clone().addScaledVector(cast[who].front, 0.42).setY(1.16);
    return { high: 1.7, wide: 1.3, aims: [box, { ...head(who, 2.2, -0.9, 0.1), must: false }, { at: hand, w: 2.6, r: 0.15, short: 0.1, of: who, must: true }] };
  }

  // ---------------------------------------------------------------- how well a place shows it
  /** How much of an aim is seen from a place, 0 to 1: its middle and both its sides, past furniture and people. */
  seen(eye, aim, bodies) {
    side.copy(aim.at).sub(eye); const long = Math.hypot(side.x, side.z) || 1;
    side.set(-side.z / long, 0, side.x / long).multiplyScalar(aim.r * 0.45);
    let sum = 0;
    for (const k of [0, -1, 1]) {
      const p = side.clone().multiplyScalar(k).add(aim.at);
      sum += this.between(eye, p, aim.short) ? 0 : this.past(eye, p, bodies, aim);
    }
    return sum / 3;
  }
  /** How much of a point people leave to see: 0 behind one of them, 1 clear of all. */
  past(eye, p, bodies, aim) {
    let open = 1;
    v.copy(p).sub(eye); const long = v.length(); v.divideScalar(long);
    for (const body of bodies) if (!(aim?.own && body.id === aim.of)) for (const b of body.balls) {
      const x = b.x - eye.x, y = b.y - eye.y, z = b.z - eye.z, along = clamp(x * v.x + y * v.y + z * v.z, 0, long - (aim?.short ?? 0));
      const d = Math.hypot(x - v.x * along, y - v.y * along, z - v.z * along);
      if (d < b.r * 1.25) open = Math.min(open, 1 - (body.soon ? 0.6 : 1) * clamp((1.25 - d / b.r) / 0.4, 0, 1));
    }
    return open;
  }
  /** The frame that holds the aims from there: where it looks and degrees up and down. */
  frame(eye, { aims, high, wide }) {
    let turn = 0, all = 0;
    for (const a of aims) { v.copy(a.at).sub(eye); const w = a.w + 0.1; turn += w * Math.atan2(v.x, -v.z); all += w; }
    turn /= all;
    const box = [9, -9, 9, -9]; let far = 0;
    for (const a of aims) {
      v.copy(a.at).sub(eye); const d = v.length(), r = Math.atan(a.r / d), yaw = Math.atan2(v.x, -v.z) - turn, up = Math.asin(v.y / d);
      box[0] = Math.min(box[0], yaw - r); box[1] = Math.max(box[1], yaw + r); box[2] = Math.min(box[2], up - r); box[3] = Math.max(box[3], up + r); far += d / aims.length;
    }
    const yaw = turn + (box[0] + box[1]) / 2, up = (box[2] + box[3]) / 2, tan = Math.tan;
    const half = Math.max(tan(Math.min(1.2, (box[3] - box[2]) / 2)) * 1.12, tan(Math.min(1.2, (box[1] - box[0]) / 2)) * 1.12 / this.aspect, high / 2 / far, wide / 2 / far / this.aspect);
    return { look: new Vector3(Math.sin(yaw) * Math.cos(up), Math.sin(up), -Math.cos(yaw) * Math.cos(up)).multiplyScalar(far).add(eye), wide: 2 * Math.atan(half) / RAD, yaw, up, far };
  }
  /** A place, judged: what it shows of the aims, how natural its lens is, how far it turns from the first view of the room (one
      must know where one is), and what stands in front in the middle of the picture. */
  judge(eye, plan, bodies) {
    const tall = this.aspect < 0.9, most = tall ? 62 : 44, f = plan.walks ? this.follow(eye, plan) : this.frame(eye, plan);
    if (f.wide > most * 1.3) return null;
    const half = f.wide * RAD / 2;
    if (eye.z > OPEN) { const ahead = eye.z - OPEN; if (f.up - half < 0.02 - Math.atan(eye.y / ahead) || f.up + half > Math.atan((CEILING - eye.y) / ahead) - 0.04) return null; }
    let shows = 0, all = 0, least = 1;
    for (const a of plan.aims) {
      if (!a.w) continue;
      let s = this.seen(eye, a, bodies);
      if (a.must) least = Math.min(least, s);
      if (s && a.front) { v.copy(eye).sub(a.at).normalize(); s *= 0.25 + 0.75 * smooth((v.dot(a.front) - a.from) / (a.to - a.from)); }
      shows += a.w * s; all += a.w;
    }
    const lens = Math.abs(f.wide - (tall ? 48 : 30)) / 30, turn = Math.atan2(Math.sin(f.yaw), Math.cos(f.yaw)), turned = smooth((Math.abs(turn) / RAD - 40) / 80);
    return { ...f, eye, least, score: shows / all - (least < 0.5 ? 0.5 : 0) - 0.12 * lens ** 2 - Math.max(0, f.wide - most) * 0.03 - 0.34 * turned - 0.4 * smooth((Math.abs(turn) - 1.75) / 0.6) - 0.5 * Math.max(0, Math.abs(eye.y - 1.5) - 0.12) };
  }
  /** Following somebody: the lens goes with the way, so its middle speaks for it. */
  follow(eye, plan) {
    const q = plan.aims[plan.aims.length >> 1].at, far = plan.aims.reduce((s, a) => s + eye.distanceTo(a.at), 0) / plan.aims.length;
    let near = 9; for (const a of plan.aims) near = Math.min(near, eye.distanceTo(a.at));
    return { look: q.clone(), wide: Math.max(this.lens(plan, far), near < 1.6 ? 90 : 0), yaw: Math.atan2(q.x - eye.x, eye.z - q.z), up: Math.asin((1.05 - eye.y) / far), far };
  }
  lens({ high, wide }, far) { return 2 * Math.atan(Math.max(high, wide / this.aspect) / 2 / far) / RAD; }
  /** What fills the picture nearer than its subject, 0 to 1; what is at its edge or low counts little: that is depth, not a screen. */
  veil(shot, plan, bodies) {
    const of = plan.aims.map((a) => a.of);
    if (!plan.walks) return this.before(shot, bodies, of);
    const all = plan.aims.filter((a, i) => i === 0 || i === plan.aims.length >> 1 || i === plan.aims.length - 1);
    const hides = all.map((a) => this.before({ ...shot, look: a.at, far: shot.eye.distanceTo(a.at) }, bodies, of));
    return (Math.max(...hides) + hides.reduce((s, h) => s + h, 0) / hides.length) / 2;
  }
  before({ eye, look, wide, far }, bodies, of) {
    const ahead = look.clone().sub(eye).normalize(), right = new Vector3().crossVectors(ahead, UP).normalize(), top = new Vector3().crossVectors(right, ahead), t = Math.tan(wide * RAD / 2), p = new Vector3();
    let hit = 0, all = 0;
    for (let j = -2; j <= 2; j++) for (let i = -3; i <= 3; i++) {
      const x = i / 3.4, y = j / 2.4, w = Math.max(0.12, 1 - Math.max(x * x, y * y)) * (y < -0.4 ? 0.4 : 1);
      p.copy(ahead).addScaledVector(right, x * t * this.aspect).addScaledVector(top, y * t).normalize().multiplyScalar(far * 0.66).add(eye);
      all += w; hit += w * (this.between(eye, p, 0) ? 1 : 1 - this.past(eye, p, bodies));
    }
    // a whole head in the picture, nearer than who it is about, is looked at first; cut by the edge it only gives depth
    const heads = bodies.filter((b) => b.head && !of.includes(b.id) && eye.distanceTo(b.head) < far * 0.75 && (p.copy(b.head).sub(eye), p.dot(ahead) > 0.2) && Math.abs(p.dot(right) / p.dot(ahead)) < t * this.aspect * 0.86 && Math.abs(p.dot(top) / p.dot(ahead)) < t);
    return hit / all + heads.reduce((s, b) => s + 0.15 / t / eye.distanceTo(b.head), 0);
  }
  /** The best place to see a moment from, and what the present one is worth for it. */
  find(focus, cast, { cut = false, hurry = false } = {}) {
    if (!focus) return { best: { ...this.named("home"), score: 1 } };
    const plan = this.aims(focus, cast), bodies = Object.values(cast).flatMap((p) => [p, ...(p.id === focus.who && focus.at === "walk" ? [] : p.trail ?? [])]).filter((b) => b.balls), known = (e) => { const j = this.judge(e, plan, bodies); if (j) j.score -= 0.8 * this.veil(j, plan, bodies); return j; };
    const middle = new Vector3(), all = plan.aims.reduce((s, a) => { middle.addScaledVector(a.at, a.w); return s + a.w; }, 0), found = [];
    middle.divideScalar(all);
    const steps = plan.walks ? [2.4, 3.1, 3.9, 4.8, 5.8] : [1.25, 1.6, 2, 2.5, 3.1, 3.8, 4.6], lanes = Object.values(cast).flatMap((p) => p.lane ?? []);
    for (const d of steps) for (let k = 0; k < 30; k++) for (const y of [1.3, 1.55, 1.85]) {
      const e = new Vector3(middle.x + Math.sin(k * 0.2094) * d, y, middle.z + Math.cos(k * 0.2094) * d);
      if (Math.abs(e.x) > 4.7 || e.z < -3.2 || e.z > 6.4 || !this.clear(e)) continue;
      if (Object.values(cast).some((p) => Math.hypot(p.head.x - e.x, p.head.z - e.z) < 0.75) || lanes.some((q) => Math.hypot(q.x - e.x, q.z - e.z) < 0.7)) continue;      // nobody walks into the eye
      const j = this.judge(e, plan, bodies);
      if (!j) continue;
      const way = e.distanceTo(this.now.eye);
      if (!cut && way < (hurry ? QUICK : 3.2) && !this.between(this.now.eye, e, 0)) j.score += 0.06 * (1 - way / 3.2);              // a move instead of a cut
      else if (v.copy(e).sub(middle).angleTo(side.copy(this.now.eye).sub(middle)) < 0.55 && Math.abs(Math.log(v.length() / side.length())) < 0.5) j.score -= 0.25;      // and a cut never to nearly the same picture
      found.push(j);
    }
    found.sort((a, b) => b.score - a.score);
    for (const j of found.slice(0, 40)) j.score -= 0.8 * this.veil(j, plan, bodies);
    const best = found.slice(0, 40).sort((a, b) => b.score - a.score)[0] ?? { ...this.named("home"), score: 0 };
    return { plan, best, here: this.shot.kind === "home" ? null : known(this.now.eye.clone()) };
  }

  // ---------------------------------------------------------------- from one view to the next
  /** Shows a moment. people(focus): everybody as they will be then, or without it as they are, {id: {id, head, front, balls, up, way
      (where they walk from here), lane (all the ways they may take meanwhile), trail (themselves on it)}}; hurry: no slow moves; at: at once;
      cut: another view, whatever the present one shows. */
  aim(focus, people, { hurry = false, at = false, cut = false } = {}) {
    const key = focus ? [focus.at, focus.who, focus.to, focus.what].join(".") : "home";
    this.focus = focus;
    if (focus && Math.max(this.aspect / this.framed, this.framed / this.aspect) > 1.2) this.key = "";         // a telephone turned round
    if (key !== this.key || cut) {
      if (this.since < (hurry ? HOLD / 2 : HOLD) && this.key && !at && !cut) return;
      const { best, here, plan } = this.find(focus, people(focus), { cut, hurry });
      this.key = key; this.plan = plan;
      this.turn(!cut && here && here.least > 0.6 && here.score > best.score - (hurry ? 0.35 : 0.13) ? here : best, focus, { hurry, at, cut });
      return;
    }
    // somebody came in between: another place, if there is one
    if (!focus || at || !this.plan || (this.checked = (this.checked ?? 0) + 1) % 9) return;
    const cast = people(), bodies = Object.values(cast), live = this.plan.walks ? [{ at: cast[focus.who].head, r: 0.22, short: 0.14, of: focus.who, own: true }] : this.aims(focus, cast).aims.filter((a) => a.must);
    this.lost = live.some((a) => this.seen(this.now.eye, a, bodies) < 0.4) ? this.lost + 1 : 0;
    if (this.lost < 3 || this.since < 1.3 || this.time - this.touched < BACK) return;
    this.lost = -12;
    const { best, here } = this.find(focus, people(focus), { hurry });
    if (best.score > (here?.score ?? 0) + 0.12) this.turn(best, focus, { hurry });
  }
  /** Looks elsewhere: a slow move when the way is short and free, a cut when it is not. */
  turn(to, focus, { hurry = false, at = false, cut = false } = {}) {
    // what the next view is about has to be in the picture already, or one would travel past things that say nothing
    const far = this.now.eye.distanceTo(to.eye), stays = far < 0.02, near = v.copy(to.look).sub(this.now.eye).angleTo(side.copy(this.now.look).sub(this.now.eye)) < Math.max(this.now.wide, this.now.wide * this.aspect) * RAD * (stays ? 0.9 : 0.55);
    const glide = !at && !cut && near && (stays || (far < (hurry ? QUICK : 3) && !this.between(this.now.eye, to.eye, 0)));
    if (!glide) { if (!at) this.cut(); this.moving = 1; this.from = null; }
    else { this.from = { eye: this.now.eye.clone(), look: this.now.look.clone(), wide: this.now.wide }; this.moving = 0; this.long = stays ? 1.1 : 1.2 + far * 0.35; }
    if (to.kind !== "home" || this.shot.kind !== "home") this.opening = this.kept ? 1 : 0;
    this.kept = true; this.framed = this.aspect;
    this.shot = { ...to, kind: to.kind ?? focus?.at, walks: this.plan?.walks && focus?.at === "walk" };
    this.since = 0; this.lost = 0; this.fresh = true; this.of = focus?.who;
  }
  /** all: where everybody is, {id: {x, z, turn, speed}}; heads: {id: their eyes}. */
  update(dt, aspect, still, all, heads) {
    this.time += dt; this.since += dt; this.aspect = aspect;
    const { shot, now, free, goal, camera } = this, home = shot.kind === "home";
    const walker = all[this.of], cuts = still || (this.fresh && !this.from);
    if (still) this.moving = 1;
    this.moving = Math.min(1, this.moving + dt / this.long);
    const e = smooth(this.moving);
    let lens = shot.wide;
    v.copy(shot.look);
    if (shot.walks) {                                        // a walker is followed a little late, as a hand would, with some room in front
      const lead = 0.3 * Math.min(1, walker.speed), late = still || this.fresh ? 1 : 1 - Math.exp(-dt * 3.4);
      this.track.lerp(v.set(walker.x + Math.sin(walker.turn) * lead, 1.06, walker.z + Math.cos(walker.turn) * lead), late);
      v.copy(this.track); lens = clamp(this.lens(this.plan, v.distanceTo(shot.eye)), 15, aspect < 0.9 ? 60 : 46);
    } else lens *= 1 - 0.045 * smooth(this.since / 9);       // a view that lasts comes a little nearer
    this.fresh = false;
    now.eye.copy(shot.eye); now.look.copy(v); now.wide = lens;
    if (this.from) { now.eye.lerpVectors(this.from.eye, shot.eye, e); now.look.lerpVectors(this.from.look, v, e); now.wide = this.from.wide + (lens - this.from.wide) * e; }
    if (this.time - this.touched > BACK && !this.pointers.size) goal.yaw = goal.pitch = goal.near = 0;
    const ease = still ? 1 : 1 - Math.exp(-dt * (this.time - this.touched > BACK ? 1.6 : 9));
    for (const name of ["yaw", "pitch", "near"]) free[name] += (goal[name] - free[name]) * ease;
    let wide = now.wide, pitch, hidden = 0, begun = 1;
    if (home) {
      // the first live picture has the frame of the still one, cut as the page cuts it; then the view opens to the whole room
      const across = Math.tan(shot.least * RAD / 2), full = Math.max(shot.wide, Math.min(2 * Math.atan(across / aspect) / RAD, 52)), cut = 2 * Math.atan(across / Math.max(STILL, aspect)) / RAD;
      if (!still) this.opening = Math.min(1, this.opening + dt / OPENING);
      begun = smooth(this.opening); wide = cut + (full - cut) * begun;
      if (e < 1) wide = now.wide + (wide - now.wide) * e;
      hidden = Math.max(0, 46 - 2 * Math.atan(Math.tan(wide * RAD / 2) * aspect) / RAD) * RAD * 0.62;      // tall pictures: a slow look over the room
    }
    const drift = still ? 0 : begun;
    camera.position.copy(now.eye);
    camera.position.x += drift * Math.sin(this.time * 0.11) * 0.05; camera.position.y += drift * Math.sin(this.time * 0.083) * 0.03;
    // the room ends in front of the first view: to look around there, the eye goes in
    const into = home && e === 1 ? Math.min(1, Math.hypot(free.yaw, free.pitch * 1.6) / 0.3) : 0;
    camera.position.z -= 3.1 * into;
    v.copy(now.look).sub(camera.position);
    const distance = v.length(), yaw = Math.atan2(v.x, v.z) + free.yaw + drift * hidden * Math.sin(this.time * 0.15);
    pitch = Math.asin(v.y / distance) + free.pitch;
    if (home && e === 1) {                                    // neither the floor nor the ceiling ends in the picture
      const ahead = Math.max(0.5, shot.eye.z - OPEN), held = (half) => { const low = half - Math.atan(shot.eye.y / ahead) + 0.015, high = Math.atan((CEILING - shot.eye.y) / ahead) - 0.04 - half; return clamp(pitch, low - 0.7 * into, Math.max(low, high) + 0.7 * into); };
      const first = held(Math.atan(Math.tan(shot.least * RAD / 2) / STILL));
      pitch = first + (held(wide * RAD / 2) - first) * begun;
    }
    // who gets up in a near view keeps their head: the eye goes up with it
    const head = !home && heads[this.of], over = head ? Math.atan2(head.y + 0.2 - camera.position.y, Math.hypot(head.x - camera.position.x, head.z - camera.position.z)) - pitch - wide * RAD * 0.45 : 0;
    this.tilt += (clamp(over, 0, 0.5) - this.tilt) * (cuts ? 1 : 1 - Math.exp(-dt * 7));
    pitch += this.tilt;
    camera.position.addScaledVector(v, 0.32 * free.near);
    v.set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)).add(camera.position);
    camera.lookAt(v);
    camera.fov = wide * (1 - 0.45 * free.near); camera.aspect = aspect;
    camera.updateProjectionMatrix(); camera.updateMatrixWorld();
    this.distance = distance * (1 - 0.32 * free.near);
  }
}
const BOX = { in: "mailbox.in", mailbox: "mailbox.in", out: "mailbox.out", tray: "tray.owner" };
