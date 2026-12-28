/* The support page (support.html). A request is a list of messages and a list of steps (support.py): both are told here in
   words, and the office (office.js, three.js) plays the same steps. The page is whole without it.
   A request belongs to whoever holds its secret: this browser draws it, keeps it in "mi-support" as the dashboard does,
   sends it in a header and never in an address. */
const Support = (() => {
  "use strict";
  const T = (s) => SUPPORT_MESSAGES[s] || s;
  const fill = (s, values) => s.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  const LOCALE = {fr: "fr-BE", nl: "nl-BE", en: "en-GB"}[PAGE_LANG];
  const list = (items) => new Intl.ListFormat(LOCALE).format(items);

  /* ---------------------------------------------------------------- the story of a request */
  const NAMES = {lotte: "Lotte", bram: "Bram", ines: "Inès", victor: "Victor", nora: "Nora", merle: "Merle"};
  const TEAM = ["lotte", "bram", "ines", "victor", "nora"];
  const ROLES = {lotte: T("reception"), bram: T("network and radio"), ines: T("site and app"), victor: T("privacy and access"), nora: T("proofreading"), merle: T("network data")};
  const name = (id) => (Object.hasOwn(NAMES, id) ? fill(T("{name} (AI)"), {name: NAMES[id]}) : T("A person"));

  // what Merle is asked for: the names of its tools (assistant/tools.py)
  const ASKED = {area_state: T("the scores"), incidents: T("the outages"), hour: T("a past hour"), find_relays: T("the repeaters"), relay: T("a repeater’s record"),
    weak_points: T("the weak points"), between_areas: T("what the provinces hear of each other"), traffic: T("the traffic"), reach: T("the coverage of a place"),
    tropo: T("the tropo forecast"), compare: T("the earlier figures")};
  const asked = (what) => (Object.hasOwn(ASKED, what) ? ASKED[what] : T("the network’s data"));

  // what an agent is doing, and has done: the verb and what follows it
  const ACTS = {
    collect: [T("is taking the request out of the letterbox"), T("took the request out of the letterbox")],
    read: [T("is reading the request"), T("read the request")],
    pass: [T("is taking the request to {to}"), T("took the request to {to}")],
    submit: [T("is taking the answer to {to}"), T("took the answer to {to}")],
    back: [T("is giving the answer back to {to}"), T("gave the answer back to {to}")],
    person: [T("is passing the request on to a person"), T("passed the request on to a person")],
    search: [T("is looking in the documentation"), T("looked in the documentation")],
    web: [T("is searching the internet"), T("searched the internet")],
    ask: [T("is asking Merle (AI) for {what}"), T("asked Merle (AI) for {what}")],
    write: [T("is writing the answer"), T("wrote an answer")],
    check: [T("is checking the facts, the figures and the links"), T("checked the facts, the figures and the links")],
    send: [T("is posting the answer"), T("posted the answer")],
    ring: [T("hears the telephone ring"), T("heard the telephone ring")],
    talk: [T("is on the telephone with you"), T("was on the telephone with you")],
    take: [T("takes over the call"), T("took over the call")],
    hangup: [T("hangs up"), T("hung up")],
  };
  // what happens to the request, whoever holds it; "" for a reason this page does not know
  const FACTS = {
    arrive: {"": T("The request arrived from the site."), mail: T("The request arrived by e-mail."), phone: T("The request arrived by telephone.")},
    sent: {"": T("The answer is on this page."), mail: T("The answer left by e-mail.")},
    wait: {"": T("The team is on other requests. Yours waits its turn."), budget: T("The team has used up its budget for now. The request waits."),
      error: T("Something failed. The team will try again."), pause: T("The team is stopped for now. The request waits, and a person can answer it.")},
    hold: {person: T("A person was asked for, and will answer."), legal: T("A person decides on legal and privacy requests."), security: T("A person handles security reports."),
      proof: T("The team could not check who owns the node. A person will look."), unsure: T("The team was not sure of its answer. A person will look."),
      limit: T("The team has reached one of its limits. A person takes over."), "": T("A person will answer. No delay is promised.")},
    close: {"": T("The request is filed."), call: T("The call is over. No request was left.")},
  };
  /** A step in words: a verb phrase about `who`, or a whole sentence. Empty for a step this page does not know. */
  function words({agent, action, by, to, what, why}, done) {
    const fact = Object.hasOwn(FACTS, action) && FACTS[action], reason = by || why;
    if (fact) return {text: Object.hasOwn(fact, reason) ? fact[reason] : fact[""]};
    const act = action === "talk" && why ? why : action !== "pass" ? action : to === "owner" ? "person" : to === "nora" ? "submit" : agent === "nora" ? "back" : "pass";
    return Object.hasOwn(ACTS, act) ? {who: agent, text: fill(ACTS[act][done ? 1 : 0], {to: name(to), what: Array.isArray(what) ? list(what) : asked(what)})} : {text: ""};
  }
  /** The steps, with what only those around them tell: another agent takes over a call (`why` "take"), or it ends without a request ("call"). */
  const told = (steps, messages) => steps.map((step, i) => {
    const before = steps.slice(0, i).findLast((one) => one.action === step.action), last = steps[i - 1];
    if (step.action === "talk" && before && before.agent !== step.agent) return {...step, why: "take"};
    return step.action === "close" && last?.action === "hangup" && !messages.some((one) => one.from === "visitor" && one.at >= last.at) ? {...step, why: "call"} : step;
  });
  /** Whether somebody is on the telephone: what they ask for is not written yet. */
  const calling = (steps) => ["ring", "talk"].includes(steps.findLast(({action}) => ["ring", "talk", "hangup"].includes(action))?.action);
  const sentence = (step) => { const {who, text} = words(step); return who ? `${name(who)} ${text}.` : text; };

  /** A request in order: each message, and after the visitor's the steps it set off. What a call leaves is written as it ends: after that call. */
  function story(messages, steps) {
    const rest = [...steps], parts = [];
    messages.forEach((message, i) => {
      parts.push({key: "m" + message.id, message});
      if (message.from !== "visitor") return;
      const next = messages.slice(i + 1).find((m) => m.from === "visitor"), end = next ? rest.findIndex((step) => step.at >= next.at && step.action !== "hangup") : -1;
      const mine = rest.splice(0, end < 0 ? rest.length : end);
      if (mine.length) parts.push({key: "s" + message.id, steps: mine});
    });
    return parts;
  }
  /** The steps by the desk the letter is on. What Merle is asked for in a row is one step. */
  function stops(steps) {
    const out = [];
    for (const step of steps) {
      if (!words(step).text) continue;
      const stays = out.length && ["wait", "sent", "close"].includes(step.action);
      const who = step.action === "arrive" ? "door" : step.action === "hold" ? "owner" : stays ? out.at(-1).who : step.agent;
      if (out.at(-1)?.who !== who) out.push({who, at: step.at, steps: []});
      const mine = out.at(-1).steps, before = mine.at(-1);
      if (step.action === "ask" && before?.action === "ask") mine[mine.length - 1] = {...step, what: [...new Set([...before.what, asked(step.what)])]};
      else if (step.action !== before?.action || step.action === "pass") mine.push(step.action === "ask" ? {...step, what: [asked(step.what)]} : step);
      else mine[mine.length - 1] = step;
    }
    return out;
  }

  /** The complete events of a Server-Sent Events stream, and what is left of the last. */
  function events(buffer) {
    const parts = buffer.split("\n\n"), rest = parts.pop();
    return [parts.flatMap((part) => {
      const event = /^event: (.+)$/m.exec(part), data = /^data: (.+)$/m.exec(part);
      return event && data ? [{event: event[1], data: JSON.parse(data[1])}] : [];
    }), rest];
  }
  /** A text cut at the addresses of this site, the only ones made into links. */
  function linked(text, origins) {
    return text.split(/(https:\/\/[^\s<>"«»“”]*[^\s<>"«»“”.,;:!?)\]’'])/).map((part, i) => {
      if (i % 2) try { if (origins.includes(new URL(part).origin)) return {href: part}; } catch { /* not an address */ }
      return part;
    }).filter(Boolean);
  }
  const took = (seconds) => (seconds < 60 ? fill(T("{n} s"), {n: Math.max(1, Math.round(seconds))}) : seconds < 3600 ? fill(T("{n} min"), {n: Math.round(seconds / 60)})
    : fill(T("{n} h"), {n: Math.round(seconds / 3600)}));

  return {T, fill, LOCALE, list, TEAM, ROLES, name, words, told, calling, sentence, story, stops, events, linked, took};
})();

if (globalThis.document) (() => {
  "use strict";
  const {T, fill, LOCALE, list, TEAM, ROLES, name, words, told, calling, sentence, story, stops, events, linked, took} = Support;
  const $ = (id) => document.getElementById(id);
  const make = (tag, props, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };
  const API = "/api/v1/support", KEY = "mi-support", DRAFT = "mi-support-draft", CODE = "mi-support-code", MERLE = "mi-merle", SECRET = /^[\w-]{43}$/;
  const MESSAGE = 2000, LINES = 12, MERLE_KEPT_MS = 7 * 86400_000;      // support.py and the dashboard say the same
  const KEPT = 30, LIST_MS = 60_000, CODE_MS = 4000;      // the list reads each of them, and support.py allows a network 60 reads a minute
  const CODE_S = 600;      // team/phone.py says the same
  const main = $("content"), title = document.title;
  const at = (ts, options) => new Date(ts * 1000).toLocaleString(LOCALE, options);
  const clock = (ts) => at(ts, {hour: "2-digit", minute: "2-digit"});
  const when = (ts) => at(ts, {dateStyle: "medium", timeStyle: "short"}), day = (ts) => at(ts, {dateStyle: "long"});
  /** The name of a request: its subject or, when none was chosen, its first words (support.py). Nobody chooses the subject of a call. */
  const named = ({category, title: words, steps}) => (steps?.some(({action}) => action === "ring") ? T("Telephone call") : category !== "other" && [...$("su-category").options].find((option) => option.value === category)?.text) || words || T("Your request");
  const calm = matchMedia("(prefers-reduced-motion: reduce)"), wide = matchMedia("(min-width: 1000px)");

  const REFUSED = {
    blocked: T("Messages from this connection are no longer accepted. The privacy page gives an address."),
    too_many: T("You have several open requests, made five in 24 hours, or wrote many messages in a row. Add a message to one of your requests, wait for an answer, or come back tomorrow."),
    full: T("Too many requests are waiting. Try again tomorrow."), rate: T("Too many attempts at once. Wait a minute, then try again."),
    too_long: T("This message is too long. Shorten it, then send it again."), closed: T("This request is closed: it takes no more messages. Make a new one."),
    network: T("No connection. Your text is still here: try again once you are back online."),
  };
  const refusal = (code) => REFUSED[code] || T("The message could not be sent. Try again in a few minutes.");
  /** The same for what carries no text of the visitor: close, delete, notify. */
  const undone = (code) => (code === "network" ? T("No connection. Nothing was changed: try again once you are back online.") : REFUSED[code] || T("This could not be done. Try again in a few minutes."));
  function state(node, kind, text) {
    if (kind) node.dataset.kind = kind; else delete node.dataset.kind;
    if (node.textContent !== text) node.textContent = text;      // the same words again would be read aloud again
  }

  /* ---------------------------------------------------------------- the requests of this browser */
  const read = (store, key) => { try { return JSON.parse(store().getItem(key)); } catch { return null; } };
  const write = (store, key, value) => { try { if (value) store().setItem(key, JSON.stringify(value)); else store().removeItem(key); return true; } catch { return false; } };
  const local = () => localStorage, session = () => sessionStorage;
  let memory = null;      // the browser refuses to keep anything: this page still knows
  function known() {
    const kept = memory || read(local, KEY);
    return kept?.v === 1 && Array.isArray(kept.threads) ? kept.threads.filter((one) => SECRET.test(one?.secret)) : [];
  }
  function keep(threads) {
    const kept = threads.length ? {v: 1, threads: threads.slice(0, KEPT)} : null;
    memory = write(local, KEY, kept) ? null : kept || {v: 1, threads: []};
  }
  const edit = (secret, patch) => keep(known().map((one) => (one.secret === secret ? {...one, ...patch} : one)));
  const add = (secret, entry) => { if (!known().some((one) => one.secret === secret)) keep([{secret, seen: 0, ...entry}, ...known()]); };
  const forget = (secret) => keep(known().filter((one) => one.secret !== secret));
  const hashOf = (one) => "#request-" + Math.round(one.at);      // names a request in the address without its secret

  async function call(path, {secret, method = "GET", body} = {}) {
    try {
      const response = await fetch(API + path, {method, cache: "no-store", headers: {...(secret && {Authorization: "Bearer " + secret}), ...(method !== "GET" && {"Content-Type": "application/json"})},
        ...(body && {body: JSON.stringify(body)})});
      const data = await response.json().catch(() => ({}));
      return response.ok ? {code: "", data} : {code: data.code || "unavailable"};
    } catch { return {code: "network"}; }
  }

  /* ---------------------------------------------------------------- the office */
  const stage = $("su-stage"), scene = $("su-scene"), now = $("su-now"), files = JSON.parse(stage.dataset.office);
  let about = null, open = null, office = null, loading = false, paused = false, seen = true, replaying = null;
  let away = false;      // the server did not answer when the page last asked it for what is on screen
  const AWAY = T("No connection to the server. What you see may be out of date; this page keeps trying.");
  const steps = () => open?.thread?.steps || [];
  const working = (thread = open?.thread) => !!thread && thread.stage === "team" && thread.state === "waiting";
  const stopped = () => about?.team?.open === false && !about.team.busy.length;

  function tell(step, again) {
    const said = step.say && make("q", {textContent: step.say, lang: open.thread.lang});
    const old = at(step.at, {dateStyle: "short"}) !== at(Date.now() / 1000, {dateStyle: "short"});
    speak(...(again ? [make("b", {textContent: old ? fill(T("Replay of {date}"), {date: at(step.at, {day: "numeric", month: "long"})}) : T("Replay")}), " "] : []),
      make("time", {textContent: clock(step.at)}), " ", make("span", {textContent: sentence(step)}), ...(said ? [" ", said] : []));
  }
  function speak(...nodes) {
    const line = make("p", {}, ...nodes);
    if (line.textContent !== now.textContent) now.replaceChildren(...line.childNodes);
  }
  /** What the caption of the office says when no replay is speaking. */
  function caption() {
    const thread = open?.thread, last = steps().findLast((step) => sentence(step)), {team} = about || {};
    // read aloud: what an agent does with this request. Not the comings and goings of the office over a form, nor what the state of the request says too
    now.setAttribute("aria-live", replaying || thread && last && words(last).who ? "polite" : "off");
    $("su-replay").hidden = !replaying && (!last || working());
    $("su-replay").textContent = replaying ? T("Stop the replay") : T("Replay the journey");
    if (replaying) return;
    if (thread && (last || working())) return last ? tell(last) : speak(T("The request is in the letterbox. An agent comes for it in a moment."));
    if (away) return speak(AWAY);
    if (!team) return speak();
    if (!team.open) return speak(T("The office is closed for now. Requests wait."));
    const busy = TEAM.filter((id) => team.busy.includes(id)).map(name);
    // who works is known to ten seconds, so nobody is said to be free
    speak(!busy.length ? T("The office is open and waits for requests.") : fill(busy.length > 1 ? T("{who} are working on requests.") : T("{who} is working on a request."), {who: list(busy)}));
  }
  /** The scene as the page is: the steps of the request on screen, or who is busy. */
  function sync() {
    if (!office || replaying) return;
    office.show(steps());
    office.presence(steps().length ? [] : about?.team?.busy || []);
  }
  const rest = () => office?.pause(paused);      // out of sight, it rests by itself

  let held = false;      // the button went away with the focus
  function control() {
    const button = $("su-pause"), gone = !office && !button.dataset.offer;
    if (gone && document.activeElement === button) held = true;
    button.hidden = gone;
    button.dataset.icon = office ? (paused ? "play" : "pause") : "";
    button.textContent = office ? "" : T("Show it in 3D");
    if (office) button.setAttribute("aria-label", paused ? T("Resume the animation") : T("Pause the animation")); else button.removeAttribute("aria-label");
    if (gone || !held) return;
    held = false;
    if (document.activeElement === document.body) button.focus({preventScroll: true});
  }
  function fail() {
    try { office?.close(); } catch { /* it already failed */ }
    office = null;
    loading = false;
    if (navigator.connection?.saveData) $("su-pause").dataset.offer = "1";      // asked for: it can be asked for again
    delete stage.dataset.live;
    scene.replaceChildren();
    if (replaying) stop(); else caption();
    control();
  }
  function openOffice() {
    if (loading) return;
    loading = true;
    delete $("su-pause").dataset.offer;
    control();
    const script = make("script", {src: files.script, async: true});
    script.addEventListener("error", fail);
    script.addEventListener("load", () => {
      const canvas = make("canvas"), names = make("div", {className: "su-names"});
      scene.append(canvas, names);
      try {
        const opened = OFFICE.open(canvas, {assets: files.assets, dark: document.documentElement.dataset.theme === "dark", calm: calm.matches, label: name, onFail: () => setTimeout(fail),
          onReady: () => setTimeout(() => {      // it may be ready before open() returns
            if (!canvas.isConnected) return opened.close();      // it failed first
            office = opened;
            stage.dataset.live = "";
            sync();
            rest();
            control();
            follow(names);
          })});
      } catch { fail(); }
    });
    document.head.append(script);
  }
  /** The names, over the heads they belong to. The nearest is written first, and one that would cover it is left out. Of a request on screen, only who had a part in it. */
  function follow(layer) {
    const plates = new Map(), {places} = office;
    const draw = () => {
      if (!office || !layer.isConnected) return;
      requestAnimationFrame(draw);
      if (document.hidden || !seen) return;
      const taken = [], width = scene.clientWidth, mine = steps().flatMap(({agent, to}) => [agent, to]);
      for (const [id, place] of Object.entries(places.call(office)).sort((a, b) => b[1].y - a[1].y)) {
        if (!plates.has(id)) { const plate = make("span", {textContent: name(id)}); layer.append(plate); plates.set(id, {plate, w: plate.offsetWidth, h: plate.offsetHeight}); }
        const {plate, w, h} = plates.get(id), x = Math.min(Math.max(place.x - w / 2, 6), width - w - 6), y = Math.max(place.y - h, 6);      // close up, the head reaches the top of the picture
        const free = place.visible && (!mine.length || mine.includes(id)) && taken.every((box) => x > box.x + box.w + 4 || x + w + 4 < box.x || y > box.y + box.h + 3 || y + h + 3 < box.y);
        plate.style.visibility = free ? "" : "hidden";
        if (!free) continue;
        taken.push({x, y, w, h});
        plate.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
      }
    };
    draw();
  }
  /** Only where it can run well: WebGL 2 on a real graphics chip. With Save-Data the visitor asks for it. */
  function offerOffice() {
    if (!files.script || !files.assets["room.bin"]) return;
    const gl = make("canvas").getContext("webgl2", {failIfMajorPerformanceCaveat: true});
    if (!gl) return;
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    if (navigator.connection?.saveData) { $("su-pause").dataset.offer = "1"; control(); } else (globalThis.requestIdleCallback || setTimeout)(openOffice);
  }
  $("su-pause").addEventListener("click", () => { if (!office) return openOffice(); paused = !paused; rest(); control(); });
  calm.addEventListener("change", () => office?.calm(calm.matches));
  new IntersectionObserver(([entry]) => { seen = entry.isIntersecting; }).observe(scene);

  /** Play the last journey again, at the scene's pace or, without it, at a reader's. The call that began it is a part of it. */
  function replay() {
    const [last, before] = story(open.thread.messages, open.thread.steps).flatMap((part) => (part.steps ? [part.steps] : [])).reverse();
    const mine = {played: !!office, steps: [...(before?.at(-1).action === "hangup" ? before : []), ...last].filter(sentence)};
    replaying = mine;
    const step = (one) => { if (replaying !== mine) return; mine.now = one.id; tell(one, true); drawStory(); };
    const end = () => { if (replaying === mine) stop(!mine.played); };
    caption();
    if (office) { paused = false; rest(); control(); return office.replay(mine.steps, step, end); }
    const next = (i) => { if (replaying !== mine) return; if (i === mine.steps.length) return end(); step(mine.steps[i]); setTimeout(next, 1400 + 45 * (mine.steps[i].say || "").length, i + 1); };
    next(0);
  }
  function stop(rewind = true) {
    replaying = null;
    if (rewind) sync();
    caption();
    if (open?.thread) drawStory();
  }
  $("su-replay").addEventListener("click", () => (replaying ? stop() : replay()));

  function drawTeam() {
    const {team} = about || {};
    main.dataset.team = !about || team?.open ? "open" : team ? "off" : "person";
    main.dataset.stage = about && !team && !steps().length ? "none" : "";
    $("su-team").hidden = !team?.open || main.dataset.view === "request";
    $("su-people").replaceChildren(...(team ? TEAM : []).map((id) => make("li", {}, make("b", {textContent: name(id)}), make("span", {textContent: ROLES[id]}),
      make("i", {textContent: team.busy.includes(id) ? T("at work") : ""}))), make("li", {}, make("b", {textContent: name("merle")}), make("span", {textContent: ROLES.merle})));
    $("su-mail").hidden = !team?.mail;
    if (team?.mail) link($("su-mail"), T("You can also write to {mail}. The same team reads it."), "mailto:" + team.mail, team.mail);
    drawPhone();
    caption();
  }
  /** A sentence with a link where its {…} is. Written once: the team is drawn every ten seconds, and the link may have the focus. */
  function link(node, words, href, textContent) {
    if (node.querySelector("a")?.getAttribute("href") === href) return;
    const [before, after] = words.split(/\{\w+\}/);
    node.replaceChildren(before, make("a", {href, textContent}), after);
  }
  function presence(busy) {
    if (!about?.team || !Array.isArray(busy)) return;
    about.team.busy = busy;
    drawTeam();
    if (!steps().length && !replaying) office?.presence(busy);
  }
  async function loadAbout() {
    const {code, data} = await call("");
    if (!open) away = !!code;      // the request on screen has its own look at the server
    if (code) return caption();
    const first = !about, before = stopped();
    about = {...data, team: data.team && {busy: [], ...data.team}};
    drawTeam();
    if (first) { if (about.team) offerOffice(); sync(); } else presence(about.team?.busy);
    if (open?.thread && stopped() !== before) drawRequest();
    if (about.accepting === false && main.dataset.view === "write") state($("su-form-state"), "warn", REFUSED.full);
  }

  /* ---------------------------------------------------------------- by telephone, where there is a line */
  const spaced = (number) => number.replace(/^(\+32)([2349])(\d{3})(\d\d)(\d\d)$/, "$1\u00a0$2\u00a0$3\u00a0$4\u00a0$5");
  const SHUT = {busy: T("The line is busy with another call. Try again in a few minutes, or write to us here."), closed: T("The line is closed for now. Write to us here, or call later.")};
  // {secret, code, lang, expires}: the code of a call to come, and what will read its request once it was typed; {code: ""}: it is worth nothing any more
  let dial = read(local, CODE);
  if (!SECRET.test(dial?.secret)) dial = null;
  function keepDial(one) {
    if (one?.secret || read(local, CODE)?.code === dial?.code) write(local, CODE, one?.secret ? one : null);      // the code kept may be another tab's
    dial = one;
  }
  const late = (one) => one.expires * 1000 < Date.now();
  function drawPhone() {
    const section = $("su-phone"), line = about?.team?.phone;
    if (!section) return;      // a page without a number (render.py: support_phone)
    section.hidden = !line || main.dataset.view !== "write";
    if (!line) return;
    const box = $("su-code"), button = $("su-code-get"), focused = document.activeElement, stale = box.dataset.of !== dial?.code;
    if (!line.open && focused === button || (!line.open || stale) && box.contains(focused)) $("su-phone-h").focus({preventScroll: true});
    link($("su-phone-call"), T("Call {number}: AI agents of the team answer, in French, Dutch or English. With your agreement, the call is turned into text; the sound is not kept."), "tel:" + line.number, spaced(line.number));
    state($("su-phone-shut"), "warn", line.open ? "" : T("The line is busy or closed right now. Write to us here, or call later."));
    section.toggleAttribute("data-shut", !line.open);
    $("su-code-help").hidden = !line.open || !!dial;
    if (!line.open) state($("su-code-state"), "", "");      // the line says it now
    button.hidden = !line.open;
    button.textContent = dial ? T("Get a new code") : T("Get a code");
    if (line.open && !section.hidden && dial?.code && dial.lang !== PAGE_LANG && !late(dial)) return void getCode();      // the line answers in the language of the code
    if (!stale) return;      // the same words again would be read aloud again
    if (!dial) { delete box.dataset.of; return box.replaceChildren(); }
    box.dataset.of = dial.code;
    if (!dial.code) return box.replaceChildren(make("p", {className: "pg-state", textContent: T("This code has been used or has expired.")}));
    const seen = make("p", {className: "su-digits"}), how = make("p"), waits = make("p", {className: "pg-state", textContent: T("This page is waiting for your call.")});
    const said = (code) => fill(T("Your code: {code}"), {code});
    seen.setAttribute("aria-hidden", "true");
    waits.dataset.kind = "wait";
    link(how, fill(T("Call {number} and type this code as soon as the menu begins. It works once, until {time}."), {number: "{number}", time: clock(dial.expires)}), "tel:" + line.number, spaced(line.number));
    const [before, after] = said("\n").split("\n");
    seen.append(before, make("b", {textContent: dial.code.replace(/(?=...$)/, "\u00a0")}), after);
    box.replaceChildren(seen, make("p", {className: "su-aloud", textContent: said([...dial.code].join(", ")) + "."}), make("div", {className: "su-next"}, how, waits));
  }
  /** Whether the code was typed: its request is there from then on. "unknown" is a code that is too old, or that a call used and left nothing while this page
      slept: the server says "waiting" of one that can still be typed. */
  async function look() {
    const mine = dial, {code, data} = await call("/thread", {secret: mine.secret});
    if (dial !== mine) return;
    if (!code) {
      keepDial(null);
      add(mine.secret, {at: data.created, category: "other"});
      location.hash = hashOf({at: data.created});
    } else if (code === "unknown") { keepDial({code: ""}); drawPhone(); }
  }
  let asking = false;
  /** A code for the next call. With the same secret as before: the code of before is worth nothing any more. */
  async function getCode() {
    if (asking) return;
    asking = true;
    const secret = dial?.secret || draw(), {code, data} = await call("/phone", {method: "POST", body: {secret, lang: PAGE_LANG}});
    asking = false;
    if (code === "exists") return dial && look();      // the code of before was typed meanwhile
    state($("su-code-state"), code && "error", code && (SHUT[code] || undone(code)));
    if (!code) keepDial({secret, code: data.code, lang: PAGE_LANG, expires: Date.now() / 1000 + CODE_S});      // by the clock of this device, which may be wrong
    else if (dial) dial = {...dial, lang: PAGE_LANG};      // the code of before still works: it is not asked again by itself
    drawPhone();
  }
  $("su-code-get")?.addEventListener("click", getCode);
  addEventListener("storage", ({key}) => {      // another tab, maybe in another language, took a code with the same secret: only that one works
    const kept = key === CODE && read(local, CODE);
    if (!dial?.secret || kept?.secret !== dial.secret || kept.code === dial.code) return;
    dial = {...kept, lang: PAGE_LANG};      // not asked again here, or the two tabs would take turns for ever
    drawPhone();
  });

  /* ---------------------------------------------------------------- one request */
  const SIDES = {visitor: T("You"), human: T("A person")};
  function text(node, body) {
    node.append(...linked(body, [location.origin, "https://bemeshlink.app"]).map((part) => (part.href ? make("a", {href: part.href, textContent: part.href}) : part)));
    return node;
  }
  function messageNode(message, thread, first) {
    const agent = message.from === "agent", node = make("li", {className: "su-said"});
    node.dataset.from = message.from;
    node.append(make("h3", {}, make("span", {textContent: agent ? name(message.agent) : SIDES[message.from]}), make("time", {textContent: when(message.at)})));
    if (message.from !== "visitor") node.append(make("p", {className: "su-by", textContent: agent ? T("Written and sent by an AI. No person read it first.")
      : message.ai ? T("Prepared with AI, read and sent by a person.") : T("Written by a person.")}));
    node.append(text(make("p", {className: "su-text", lang: thread.lang}), message.text));
    const {contact, context, transcript} = (first && thread.sent) || {};
    if (contact || context?.view || transcript?.length) {
      const facts = make("dl");
      const fact = (label, value) => value && facts.append(make("dt", {textContent: label}), make("dd", {}, value));
      fact(T("To reach you"), contact);
      fact(T("On your screen"), onScreen(context));
      fact(T("Your conversation with Merle"), transcript?.length ? talk(transcript) : "");
      node.append(make("details", {className: "pg-fold"}, make("summary", {textContent: T("What was sent with it")}), facts));
    }
    return node;
  }
  const PLACES = JSON.parse(main.dataset.places);
  const onScreen = ({view, area, relay} = {}) => [view, area].map((id) => PLACES[id] || id).concat(relay ? fill(T("Repeater {key}"), {key: relay.slice(0, 8)}) : []).filter(Boolean).join(" · ");
  const talk = (lines) => make("div", {className: "su-talk"}, ...lines.map((line) => make("p", {}, make("b", {textContent: line.role === "user" ? T("You") : name("merle")}), " " + line.text)));

  /** The steps of one journey, by desk. The yellow letter stands where the request is, and slides when it moves. */
  function drawRoute(node, mine, live) {
    const again = mine.some((step) => step.id === replaying?.now) && replaying, reached = again ? again.now : live ? mine.at(-1).id : null;
    const desks = stops(mine), told = reached === null ? desks : stops(mine.filter((step) => step.id <= reached)), here = reached === null ? -1 : told.length - 1;
    const summary = node.querySelector("summary"), route = node.querySelector("ol"), details = node.querySelector("details");
    const people = [...new Set(desks.map((desk) => desk.who).filter((who) => who !== "door"))].map((who) => (who === "owner" ? T("a person") : name(who)));
    summary.replaceChildren(make("b", {textContent: !live || away ? T("The journey") : stopped() || mine.at(-1).action === "wait" ? T("The request waits") : T("In the office now")}),
      ...(live ? [] : [make("span", {textContent: fill(T("{who}, in {time}"), {who: list(people), time: took(mine.at(-1).at - mine[0].at)})})]));
    if ((live || again) && !node.dataset.moving) details.open = true;
    if (!live && !again && node.dataset.moving && !node.dataset.again) details.open = false;      // over: the answer takes the place
    node.dataset.moving = live || again ? "1" : "";
    node.dataset.again = again ? "1" : "";
    const before = route.querySelector("[data-step]")?.offsetTop;
    route.replaceChildren(...desks.map((desk, i) => {
      const lines = told[i]?.steps || [];
      const item = make("li", {}, make("p", {className: "su-desk"}, make("b", {textContent: desk.who === "door" ? T("Letterbox") : name(desk.who)}),
        ...(ROLES[desk.who] ? [" ", make("span", {textContent: ROLES[desk.who]})] : []), make("time", {textContent: clock(desk.at)})));
      for (const step of lines) {
        const {who, text: said} = words(step, !(i === here && step === lines.at(-1)));
        item.append(make("p", {textContent: who ? said[0].toLocaleUpperCase(LOCALE) + said.slice(1) + "." : said}));
        if (step.say) item.append(make("p", {}, make("q", {textContent: step.say, lang: open.thread.lang})));
      }
      if (i === here) item.dataset.step = "now"; else if (here >= 0 && i > here) item.dataset.step = "later";
      return item;
    }));
    const letter = route.querySelector('[data-step="now"]'), moved = letter && before !== letter.offsetTop;
    if (moved && again && wide.matches) letter.scrollIntoView({block: "nearest", behavior: calm.matches ? "auto" : "smooth"});      // beside the scene; under it, the scene is what is watched
    if (moved && before !== undefined && !calm.matches)
      letter.animate([{transform: `translateY(${before - letter.offsetTop}px)`}, {transform: "none"}], {duration: 420, easing: "cubic-bezier(.2,.75,.3,1)", pseudoElement: "::before"});
  }
  const nodes = new Map();      // what is already drawn stays: a fold left open, a selection
  function drawStory() {
    const {thread} = open, box = $("su-story"), parts = story(thread.messages, thread.steps), last = parts.findLast((part) => part.steps);
    parts.forEach((part, i) => {
      let node = nodes.get(part.key);
      if (!node) nodes.set(part.key, node = part.message ? messageNode(part.message, thread, !i) : make("li", {className: "su-route"}, make("details", {}, make("summary"), make("ol"))));
      if (part.steps) drawRoute(node, part.steps, working() && part === last);
      if (box.children[i] !== node) box.insertBefore(node, box.children[i] || null);
    });
    while (box.children.length > parts.length) box.lastChild.remove();
  }
  const answers = (thread) => thread.messages.filter((message) => message.from !== "visitor");
  function standing(thread) {
    const last = answers(thread).at(-1), step = thread.steps.at(-1);
    if (thread.state === "closed" && step?.why === "call") return ["", sentence(step)];
    if (thread.state === "closed") return ["", ({visitor: T("You closed this request."), time: T("Closed after a long silence.")}[thread.closed_by] || T("This request is closed."))
      + (thread.expires ? " " + fill(T("It will be deleted on {date}."), {date: day(thread.expires)}) : "")];
    if (thread.state === "answered") return ["done", last?.from === "human" ? T("A person has answered.") : T("The team has answered.")];
    if (calling(thread.steps)) return ["wait", T("The call is under way. If you leave a request, it will appear here once you hang up.")];
    if (thread.stage === "team" && step?.action === "wait") return ["wait", sentence(step)];
    if (thread.stage === "team") return stopped() ? ["wait", T("The team is stopped for now. The request waits, and a person can answer it.")] : ["wait", T("The team is working on your request.")];
    return ["wait", T("A person will answer. No delay is promised.")];
  }
  function refocus() {      // the button used is gone
    const focused = document.activeElement;
    if (focused === document.body || focused?.closest("[hidden]")) $("su-request-h").focus({preventScroll: true});
  }
  function drawRequest() {
    const {thread, secret} = open, closed = thread.state === "closed", answer = answers(thread).at(-1), used = document.activeElement !== document.body;
    $("su-request-h").textContent = named(thread);
    state($("su-state"), ...(away ? ["warn", AWAY] : standing(thread)));
    drawStory();
    $("su-jump").hidden = thread.state !== "answered";
    $("su-reply").hidden = closed || calling(thread.steps);
    $("su-person").hidden = thread.stage !== "team" && thread.stage !== "done";
    $("su-close").hidden = closed;
    const button = $("su-notify");
    button.hidden = closed || !("PushManager" in globalThis && "Notification" in globalThis && navigator.serviceWorker);
    button.textContent = T("Notify me");
    button.setAttribute("aria-pressed", String(thread.notify));
    $("su-request-back").replaceChildren(...(known().length > 1 ? [make("a", {href: "#requests", textContent: T("Your requests")})] : []), make("a", {href: "#new", textContent: T("New request")}));
    if (used) refocus();
    if (!answer) return;
    if (document.hidden) document.title = known().find((one) => one.secret === secret)?.seen < answer.id ? `${T("New reply")} · ${title}` : title;
    else edit(secret, {seen: answer.id});
  }

  /** What the server says of the request on screen. Steps it did not hold yet are played. */
  function take(data) {
    const before = open.thread, last = before?.steps.at(-1)?.id || 0;
    away = false;
    open.thread = {...data, steps: told(data.steps || [], data.messages)};
    edit(open.secret, {at: data.created, category: data.steps?.some(({action}) => action === "ring") ? "other" : data.category});
    if (!before) history.replaceState(null, "", hashOf({at: data.created}));
    drawTeam();
    drawRequest();
    if (before) play(open.thread.steps.filter((step) => step.id > last)); else sync();
  }
  function play(fresh) {
    if (!fresh.length) return;
    if (replaying) stop(); else if (office) for (const step of fresh) office.play(step);
    caption();
  }
  async function load(mine) {
    const {code, data} = await call("/thread", {secret: mine.secret});
    if (open !== mine) return;
    if (code === "unknown") {
      forget(mine.secret);
      location.replace(mine.thread && calling(steps()) ? "#ended" : "#gone");
      return;
    }
    if (!code) return take(data);
    away = true;
    if (mine.thread) drawRequest();
    else state($("su-state"), "error", T("The request could not be read. This page keeps trying."));
  }

  let wake = () => {};
  const pause = (ms) => new Promise((done) => { const timer = setTimeout(done, ms); wake = () => { clearTimeout(timer); done(); }; });
  /** Keep the request on screen up to date: a stream while the team works, a look now and then after. */
  async function watch(mine) {
    let failed = 0;
    while (open === mine) {
      if (working()) {
        failed = await listen(mine) ? 0 : failed + 1;
        if (open === mine && working()) await pause(Math.min(15_000, 1000 * 2 ** failed) * (0.8 + 0.4 * Math.random()));
      } else await pause(!mine.thread ? 5_000 : document.hidden || mine.thread.state === "closed" ? 300_000 : away ? 10_000 : 30_000);
      if (open === mine) await load(mine);
    }
  }
  /** One stream, until it ends, falls silent or the team is done; whether it began. */
  async function listen(mine) {
    const quit = mine.quit = new AbortController();
    let timer, began = false, rest = "";
    const alive = () => { clearTimeout(timer); timer = setTimeout(() => quit.abort(), 40_000); };      // the server speaks every 15 s
    alive();
    try {
      const response = await fetch(`${API}/thread/live?after=${steps().at(-1)?.id || 0}`, {headers: {Authorization: "Bearer " + mine.secret}, cache: "no-store", signal: quit.signal});
      if (!response.ok || !response.body) return false;
      const reader = response.body.getReader(), decoder = new TextDecoder();
      for (;;) {
        const {value, done} = await reader.read();
        if (done) break;
        alive();
        const [found, left] = events(rest + decoder.decode(value, {stream: true}));
        rest = left;
        for (const {event, data} of found) {
          if (event === "hello" || event === "office") { began = true; presence(data.busy); if (away) await load(mine); }
          if (event === "step" && data.id > (steps().at(-1)?.id || 0)) {
            if (data.action === "hangup") await load(mine);      // alone, it does not say what the call leaves
            else { open.thread.steps = told([...steps(), data], open.thread.messages); drawRequest(); play([data]); }
          }
          if (event === "thread") await load(mine);
          if (open !== mine || !working()) { quit.abort(); return began; }
        }
      }
    } catch { /* cut: the caller reads the request again, then listens again */ } finally { clearTimeout(timer); quit.abort(); }
    return began;
  }
  document.addEventListener("visibilitychange", () => { if (document.hidden) return; document.title = title; if (open?.thread) drawRequest(); if (dial?.secret) look(); loadAbout(); wake(); });
  addEventListener("online", () => wake());

  /* ---------------------------------------------------------------- what the visitor does with it */
  async function act(path, body, method = "POST") {
    const mine = open, {code, data} = await call("/thread" + path, {secret: mine.secret, method, body});
    if (open !== mine) return code;
    if (code) state($("su-said"), "error", (body.text ? refusal : undone)(code)); else if (method === "POST") { state($("su-said"), "", ""); take(data); }
    refocus();
    wake();
    return code;
  }
  const more = $("su-more");
  function complain(field, message) {
    $(field.id + "-error").textContent = message;
    if (message) { field.setAttribute("aria-invalid", "true"); field.focus(); } else field.removeAttribute("aria-invalid");
  }
  const typed = new Map();      // the message begun in each request that was left
  async function say(words) {
    if (main.dataset.sending) return;
    const {secret} = open, sent = more.value;
    main.dataset.sending = "1";
    if (!await act("", {text: words})) {      // what was typed meanwhile, here or in another request, stays
      if (typed.get(secret) === sent) typed.delete(secret);
      if (open?.secret === secret && more.value === sent) more.value = "";
    }
    delete main.dataset.sending;
  }
  $("su-reply").addEventListener("submit", (event) => {
    event.preventDefault();
    complain(more, more.value.trim() ? "" : T("Write your message first."));
    if (more.value.trim()) say(more.value.trim());
  });
  $("su-person").addEventListener("click", () => say([T("I would like a person to answer me."), more.value.trim()].filter(Boolean).join("\n\n")));
  $("su-jump").addEventListener("click", () => {
    const answer = [...$("su-story").querySelectorAll('.su-said:not([data-from="visitor"])')].at(-1);
    answer.tabIndex = -1;
    answer.focus({preventScroll: true});
    answer.scrollIntoView({behavior: calm.matches ? "auto" : "smooth"});
  });
  $("su-copy").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(`${location.origin}/support#support=${open.secret}`); state($("su-said"), "done", T("Link copied. Whoever has it can read and answer this request.")); }
    catch { state($("su-said"), "error", T("The browser refused to copy. Allow the clipboard, then try again.")); }
  });
  $("su-close").addEventListener("click", () => act("/close", {}));
  const sure = (on) => { $("su-sure").hidden = !on; $("su-delete").setAttribute("aria-expanded", String(on)); (on ? $("su-keep") : $("su-delete")).focus(); };
  $("su-delete").addEventListener("click", () => sure($("su-sure").hidden));
  $("su-keep").addEventListener("click", () => sure(false));
  $("su-erase").addEventListener("click", async () => {
    const {secret} = open, code = await act("", {}, "DELETE");
    if (code && code !== "unknown") return;
    forget(secret);
    location.replace("#erased");
  });
  $("su-notify").addEventListener("click", async () => {
    if (open.thread.notify) return act("/push", {off: true});
    const subscription = await subscribe().catch(() => null);
    if (!subscription) return state($("su-said"), "warn", T("Notifications are not available here, or were refused."));
    act("/push", {endpoint: subscription.endpoint, keys: subscription.keys});
  });
  /** The browser has one subscription for the whole site, shared with the outage alerts (lib/logic/pwa.js). */
  async function subscribe() {
    if (await Notification.requestPermission() !== "granted") return null;
    await navigator.serviceWorker.register("/sw.js");
    const {pushManager} = await navigator.serviceWorker.ready, before = await pushManager.getSubscription(), alerts = read(local, "mi-alerts:/") || {};
    let one = before;
    if (!one) {
      const response = await fetch("/api/v1/push", {cache: "no-store"}), {public_key: key} = response.ok ? await response.json() : {};
      if (!key) return null;
      one = await pushManager.subscribe({userVisibleOnly: true, applicationServerKey: key});
    }
    write(local, "mi-alerts:/", {...alerts, support: true, enabled: !!alerts.enabled || (!!before && !alerts.support)});
    return one.toJSON();
  }

  /* ---------------------------------------------------------------- the form */
  const form = $("su-form"), message = $("su-message"), attach = $("su-attach");
  /** The conversation with Merle that this browser keeps (views/ask/session.ts), and the message it proposed to pass on. */
  function conversation() {
    const kept = read(local, MERLE), turns = kept?.v === 1 && Date.now() - kept.at < MERLE_KEPT_MS && Array.isArray(kept.turns) ? kept.turns : [];
    const cut = (said) => [...String(said).replace(/\[\[([0-9a-f]+)\]\]/g, "$1").replace(/\*\*|`/g, "")].slice(0, MESSAGE).join("").trim();
    const lines = turns.filter((turn) => turn?.answer && turn.question).flatMap((turn) => [{role: "user", text: cut(turn.question)}, {role: "assistant", text: cut(turn.answer)}]).slice(-LINES);
    return {kept, lines, handoff: turns.at(-1)?.handoff, context: turns.at(-1)?.context};
  }
  function fillForm() {
    const {lines, handoff, context} = conversation(), typed = read(session, DRAFT), draft = location.hash === "#draft" && handoff ? {category: handoff.category, message: handoff.summary, contact: typed?.contact}
      : typed || (handoff ? {category: handoff.category, message: handoff.summary} : {});
    form.category.value = draft.category || "";
    message.value = draft.message || "";
    form.contact.value = draft.contact || "";
    $("su-drafted").hidden = !handoff || message.value !== handoff.summary;
    $("su-attached").hidden = !lines.length;
    attach.checked = !!handoff;
    if (location.hash === "#draft" && handoff) {      // once: read again, the page takes what the visitor made of it
      write(session, DRAFT, draft);
      history.replaceState(null, "", "#new");
    }
    $("su-talk").replaceChildren(...talk(lines).childNodes, ...(context ? [make("p", {}, make("b", {textContent: T("On your screen")}), " " + onScreen(context))] : []));
    talked();
  }
  const talked = () => { $("su-talk").hidden = !attach.checked; };
  attach.addEventListener("change", talked);
  form.addEventListener("input", () => {
    if (message.value.trim()) complain(message, "");
    write(session, DRAFT, {category: form.category.value, message: message.value, contact: form.contact.value});
  });
  const draw = () => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=/g, "");
  let tried = {body: "", secret: ""};      // the same request sent again after a lost answer is the same thread
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (main.dataset.sending) return;
    if (!message.value.trim()) return complain(message, T("Write your message first."));
    const {kept, lines, context} = conversation(), contact = form.contact.value.trim(), joined = attach.checked && lines.length;
    const request = {category: form.category.value || "other", message: message.value.trim(), lang: PAGE_LANG, ...(contact && {contact}), ...(joined && {transcript: lines}), ...(joined && context && {context}),
      ...(form.website.value && {website: form.website.value})};
    if (tried.body !== JSON.stringify(request)) tried = {body: JSON.stringify(request), secret: draw()};
    const {secret} = tried;
    main.dataset.sending = "1";
    state($("su-form-state"), "wait", T("Sending…"));
    let {code, data} = await call("", {method: "POST", body: {secret, ...request, ...(about?.team && {team: true})}});      // team: the agents answer only who read that they would
    if (code === "network" || code === "unavailable") {      // only the answer may be lost: a request that arrived stays in its writer's hands
      const arrived = await call("/thread", {secret});
      if (!arrived.code) ({code, data} = arrived);
    }
    delete main.dataset.sending;
    if (code) return state($("su-form-state"), "error", refusal(code));
    state($("su-form-state"), "", "");
    tried = {body: "", secret: ""};
    write(session, DRAFT, null);
    if (joined) write(local, MERLE, kept.hidden ? {v: 1, at: Date.now(), turns: [], hidden: true} : null);      // it now stands in the request
    add(secret, {at: data.created, category: data.category});
    location.hash = hashOf({at: data.created});
  });

  /* ---------------------------------------------------------------- the list, and where the visitor is */
  const LABELS = {closed: T("Closed"), answered: T("Answered"), team: T("The team is on it"), person: T("Waits for a person")};
  async function drawList() {
    const mine = known(), rows = $("su-rows");
    if (rows.dataset.of !== mine.map(hashOf).join()) {      // else only the words change: the link that has the focus stays
      rows.dataset.of = mine.map(hashOf).join();
      rows.replaceChildren(...mine.map((one) => make("li", {}, make("a", {href: hashOf(one), textContent: named(one)}), make("time", {textContent: when(one.at)}), make("span", {className: "pg-state"}))));
    }
    await Promise.all(mine.map(async (one, i) => {
      const {code, data} = await call("/thread", {secret: one.secret}), label = rows.children[i]?.lastChild;
      if (!label) return;
      if (code === "unknown") { forget(one.secret); return state(label, "", T("Deleted")); }
      if (code) return state(label, "warn", T("Could not be read"));
      rows.children[i].firstChild.textContent = named(data);
      if (answers(data).at(-1)?.id > one.seen) return state(label, "done", T("New reply"));
      state(label, data.state === "waiting" ? "wait" : "", LABELS[data.state] || LABELS[data.stage] || LABELS.person);
    }));
  }

  const VIEWS = {write: $("su-write"), list: $("su-list"), request: $("su-request")};
  function enter(view) {
    const before = main.dataset.view;
    main.dataset.view = view;
    for (const [id, node] of Object.entries(VIEWS)) node.hidden = id !== view;
    const lost = memory && view !== "write";
    state($("su-notice"), lost ? "warn" : "", lost ? T("This browser refuses to keep anything. Copy the private link before you leave this page.") : "");
    for (const node of document.querySelectorAll(".su-kept")) node.hidden = !!memory;
    drawTeam();
    if (before) {      // not on arrival: the page is then read from its top
      VIEWS[view].querySelector("h2").focus({preventScroll: true});
      if (main.dataset.stage !== "none" && !wide.matches) stage.scrollIntoView(); else scrollTo(0, 0);
    }
  }
  function leave() {
    if (!open) return;
    typed.set(open.secret, more.value);
    open.quit?.abort();
    open = null;
    away = false;
    nodes.clear();
    $("su-story").replaceChildren();
    $("su-jump").hidden = true;
    if (replaying) stop(false);
    sync();
  }
  function show(one) {
    if (open?.secret === one.secret) return;
    leave();
    const mine = open = {secret: one.secret, thread: null};
    $("su-request-h").textContent = named(one);
    for (const id of ["su-reply", "su-sure"]) $(id).hidden = true;
    more.value = typed.get(one.secret) || "";
    complain(more, "");
    state($("su-said"), "", "");
    enter("request");
    state($("su-state"), "wait", T("Loading the request…"));
    load(mine).then(() => watch(mine));
  }
  function go() {
    const {hash} = location, link = /^#support(?:=|%3D)(.*)$/i.exec(hash), mine = known();
    if (link) {      // the private link: out of the address bar before anything else
      history.replaceState(null, "", location.pathname + location.search);
      if (!SECRET.test(link[1])) { go(); return state($("su-notice"), "warn", T("This private link is not complete. Copy it again, whole, from where you found it.")); }
      add(link[1], {at: Date.now() / 1000, category: "other"});
      return show({secret: link[1]});
    }
    const chosen = mine.find((one) => hashOf(one) === hash) || (mine.length === 1 && !hash && mine[0]);
    if (chosen) return show(chosen);
    leave();
    if (mine.length && !["#new", "#draft"].includes(hash)) { enter("list"); drawList(); } else {
      $("su-write-back").hidden = !mine.length;
      enter("write");
      fillForm();
    }
    if (hash === "#gone") state($("su-notice"), "warn", T("This request no longer exists. It was deleted, by you, by the site or because its time was over."));
    if (hash === "#erased") state($("su-notice"), "done", T("The request was deleted."));
    if (hash === "#ended") state($("su-notice"), "done", T("This call was erased, or ended before you spoke. We keep nothing of what you said. If you did speak, our voice supplier erases its copy within a day."));
  }
  addEventListener("hashchange", go);
  for (const link of document.querySelectorAll(".pg-band nav a")) link.addEventListener("click", () => { link.hash = location.hash; });      // the same request in the other language
  setInterval(() => { if (!document.hidden) loadAbout(); }, 10_000);      // the server answers it from memory
  setInterval(() => { if (!document.hidden && main.dataset.view === "list") drawList(); }, LIST_MS);
  setInterval(() => { if (dial?.secret) look(); }, CODE_MS);
  go();
  if (dial) look();
  loadAbout();
})();
