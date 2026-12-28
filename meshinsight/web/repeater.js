// "My repeater": find it, prove it with one advert signed by the radio, then describe it.
// The proof is the one of "My node" (node.js): while it lasts, the request and its token live in the address (#id.token,
// which the browser never sends). Once proven, the same token is the owner's key: this browser keeps it ("rp-mine"), and
// the private link (#key.token) carries it to another device.
(() => {
  "use strict";
  const T = (s) => REPEATER_MESSAGES[s] || s;
  const LOCALE = PAGE_LANG === "en" ? "en-GB" : PAGE_LANG + "-BE";
  const PROOFS = "/api/v1/privacy/requests", API = "/api/v1/repeaters", MINE = "rp-mine";
  const SHOWN = 20;             // repeaters listed for a name
  const HEARD_S = 120;          // without news of the advert, say what to check
  const $ = (id) => document.getElementById(id);
  const when = (ts, options = { dateStyle: "long", timeStyle: "short" }) => new Date(ts * 1000).toLocaleString(LOCALE, options);
  const ERRORS = {
    403: T("This repeater is hidden. Show it again on the page “My node” first."),
    429: T("Too many requests from your connection. Try again in a minute."),
    503: T("The service does not answer right now. Try again later."),
  };
  let timer = 0;                // the next look at the proof
  let request = "";             // the one the steps on screen are about
  let now = 1, sent = 0;        // the step, and when the owner said the advert was sent
  let held = null;              // the repeater on screen: {key, token, safe, shown, placed}: safe, when the browser keeps it; shown, when the site has its page; placed, when it knows where it stands

  function say(id, kind, text) {
    $(id).dataset.kind = kind;
    put(id, text);
  }
  // not read out again, nor taken out of a selection, when nothing changed
  function put(id, text) { if ($(id).textContent !== text) $(id).textContent = text; }

  function show(id) {
    const hidden = $(id).hidden;
    for (const part of ["rp-find", "rp-proof", "rp-own"]) $(part).hidden = part !== id;
    // the 3D scanner (scanner.js), where the site has one, works on the repeater on screen
    document.dispatchEvent(new CustomEvent("rp-own", { detail: id === "rp-own" ? { key: held.key, token: held.token, shown: held.shown, placed: held.placed } : null }));
    return hidden;
  }

  async function call(path, token, body, method = body ? "POST" : "GET") {
    const headers = token ? { Authorization: "Bearer " + token } : {};
    if (body) headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await fetch(path, { method, headers, cache: "no-store", body: body && JSON.stringify(body) });
    } catch (error) { throw new Error(T("No connection to the site.")); }
    if (!response.ok) throw Object.assign(new Error(ERRORS[response.status] || T("The request was refused.")), { status: response.status });
    return response.json();
  }

  /* ---------------------------------------------------------------- what this browser holds: [{key, token, name}] */
  let kept = [];
  function mine() {
    try {
      kept = JSON.parse(localStorage.getItem(MINE) || "[]");
    } catch (error) { /* storage is disabled: what this page knows */ }
    return kept;
  }
  /** Whether the browser really kept them. */
  function keep(repeaters) {
    kept = repeaters;
    try {
      localStorage.setItem(MINE, JSON.stringify(repeaters));
      return true;
    } catch (error) { return false; }
  }
  const forget = (key, token) => keep(mine().filter((r) => r.key !== key || r.token !== token));

  /* ---------------------------------------------------------------- 1. find */
  function find(key = "", kind = "", text = "") {
    clearTimeout(timer);
    $("rp-list").replaceChildren(...mine().map((r) => {
      const row = document.createElement("li"), link = document.createElement("a"), start = document.createElement("span");
      link.href = "#key=" + r.key;
      link.addEventListener("click", () => { if (link.hash === location.hash) route(); });      // refused a moment ago: ask again
      start.className = "rp-key";
      start.textContent = r.key.slice(0, 8);
      link.append(r.name, start);
      row.append(link);
      return row;
    }));
    $("rp-mine").hidden = !kept.length;
    $("rp-q").value = key;
    choices([]);
    say("rp-note", kind, text);
    show("rp-find");
    if (key) search(kind, text);
  }

  // one yellow button at a time: searching, then choosing
  function choices(nodes, total = 0) {
    $("rp-found").replaceChildren(...nodes.map((node) => {
      const label = document.createElement("label"), input = document.createElement("input"), words = document.createElement("span");
      const name = document.createElement("b"), start = document.createElement("span");
      Object.assign(input, { type: "radio", name: "key", value: node.pk, required: true, checked: nodes.length === 1 });
      name.textContent = node.name;
      start.className = "rp-key";
      start.textContent = node.pk.slice(0, 8);
      words.append(name, start);
      label.append(input, words);
      return label;
    }));
    $("rp-more").textContent = total > SHOWN ? T("{n} repeaters match. Not in the list? Give more of the name.").replace("{n}", total) : "";
    $("rp-pick").hidden = !nodes.length;
    $("rp-go").classList.toggle("is-primary", !nodes.length);
  }

  async function search(kind = "", text = "") {
    // the key alone, a line of the console or a contact link of the app: the 64 characters are enough
    const asked = $("rp-q").value.trim(), key = (/\b[0-9a-f]{64}\b/i.exec(asked) || [""])[0].toLowerCase();
    let found = [], total = 0;
    $("rp-go").disabled = true;
    say("rp-note", kind, text);
    try {
      // by name, only those whose description the site shows
      const { data } = await call("/api/v1/nodes?" + new URLSearchParams({ q: key || asked, limit: SHOWN, ...(!key && { region: true }) }));
      found = data.items.filter((node) => node.type !== "chat" && node.type !== "sensor");
      total = data.total;
    } catch (error) {
      if (!key) say("rp-note", "error", error.message);
    }
    $("rp-go").disabled = false;
    if ($("rp-q").value.trim() !== asked) return;        // changed meanwhile: not what is asked any more
    // a key the site does not know may still prove itself
    if (key && !found.length) found = [{ pk: key, name: T("Unknown to the site so far") }];
    choices(found, total);
    if (!found.length && !$("rp-note").textContent) say("rp-note", "error", T("No repeater has this name here. Try part of it, or its public key."));
  }

  async function claim(key) {
    const made = await call(PROOFS, "", { key, action: "claim" });
    history.replaceState(null, "", "#" + made.id + "." + made.token);
    await route();
  }

  /* ---------------------------------------------------------------- 2. prove */
  function step(n) {
    now = n;
    [...$("rp-steps").children].forEach((item, i) => {
      item.dataset.step = i + 1 < n ? "done" : i + 1 === n ? "now" : "";
      if (i + 1 === n) item.setAttribute("aria-current", "step"); else item.removeAttribute("aria-current");
    });
  }

  function go(n) {
    step(n);
    sent = n === 4 ? Date.now() : 0;
    waiting();
    const item = $("rp-steps").children[n - 1];
    item.tabIndex = -1;
    item.focus();
  }

  function waiting() {
    const late = now === 4 && Date.now() - sent > HEARD_S * 1000;
    $("rp-nothing").hidden = !late;
    if (now === 4) say("rp-state", late ? "warn" : "wait", late ? T("Nothing heard yet.") : T("Waiting for the advert…")); else say("rp-state", "", "");
  }

  async function watch(id, token) {
    const at = location.hash;
    let r;
    try {
      r = await call(`${PROOFS}/${id}`, token);
    } catch (error) {
      if (location.hash !== at) return;
      if (error.status === 404) {
        history.replaceState(null, "", location.pathname);
        return find("", "error", T("This request has expired or was replaced. Ask for a new code."));
      }
      if ($("rp-proof").hidden) find("", "error", error.message); else say("rp-state", "error", error.message);
      timer = setTimeout(route, 30000);
      return;
    }
    if (location.hash !== at) return;
    if (r.action !== "claim") return find();        // a request of the page My node
    if (r.state === "cancelled") {
      history.replaceState(null, "", location.pathname);
      return find("", "error", T("This radio is neither a repeater nor a room: it cannot be described here. Put its usual name back, then send an advert."));
    }
    if (r.state !== "open") return proven(r.key, token, at);
    const late = r.expires * 1000 < Date.now();
    held = { key: r.key };
    if (request !== id) { request = id; step(1); }
    $("rp-proof-h").textContent = T("Prove it with the radio");
    $("rp-why").hidden = false;
    $("rp-steps").hidden = $("rp-care").hidden = late;       // a code that works no more is not shown
    $("rp-renew").hidden = !late;
    put("rp-rename", "set name " + r.code);
    put("rp-heard", T("It usually takes less than a minute. This page checks by itself. Last check: {time}.").replace("{time}", new Date().toLocaleTimeString(LOCALE)));
    put("rp-until", late ? "" : T("This code works until {date}. You can close this page and come back to the same address.").replace("{date}", when(r.expires)));
    if (late) say("rp-state", "error", T("This code has expired.")); else waiting();
    if (show("rp-proof")) $("rp-proof").focus();
    if (!late) timer = setTimeout(route, 10000);
  }

  // first the usual name: hidden here or not, the radio carries the code until its owner puts it back
  async function proven(key, token, at) {
    let name = "";
    try {
      name = (await hold(key, token)).name;
    } catch (error) {
      if (location.hash !== at) return;
      if (error.status === 401) return lost(key, token);
      held = { key, token };
    }
    if (location.hash !== at) return;
    $("rp-proof-h").textContent = T("Your radio has proven it");
    $("rp-why").hidden = $("rp-care").hidden = $("rp-renew").hidden = true;
    $("rp-steps").hidden = false;
    say("rp-state", "done", T("This repeater is yours. One thing left: its name."));
    put("rp-restore", "set name " + (name || "…"));
    document.querySelector('[data-copy="rp-restore"]').hidden = !name;       // pasted, "…" would become its name
    put("rp-until", "");
    step(5);
    show("rp-proof");
    $("rp-proof").focus();
  }

  /* ---------------------------------------------------------------- 3. describe */
  /** The repeater as its owner sees it, then kept in this browser. */
  async function hold(key, token) {
    const own = await call(`${API}/${key}/mine?lang=${PAGE_LANG}`, token);
    held = { key, token, safe: keep([{ key, token, name: own.name || key.slice(0, 8) }, ...mine().filter((r) => r.key !== key)]) };
    return own;
  }

  // the latest proof wins: a token that lost its repeater is good for nothing
  function lost(key, token) {
    forget(key, token);
    history.replaceState(null, "", "#key=" + key);
    find(key, "error", T("This repeater was proven again elsewhere, or its data was erased. If it is yours, prove it again."));
  }

  /** Whether the site shows this repeater, and so its description, and whether it knows where it stands. Without an answer, as if it did. */
  const known = (key) => call("/api/v1/nodes?" + new URLSearchParams({ q: key, region: true, limit: 1 }))
    .then(({ data }) => ({ shown: data.total > 0, placed: data.items[0]?.lat != null }), () => ({ shown: true, placed: true }));

  async function open(key, token) {
    const at = location.hash;
    let own;
    try {
      own = await hold(key, token);
      Object.assign(held, await known(key));
    } catch (error) {
      if (location.hash !== at) return;
      if (error.status === 401) return lost(key, token);
      find("", "error", error.message);
      if (!error.status || error.status > 403) timer = setTimeout(route, 30000);
      return;
    }
    if (location.hash !== at) return;
    // the token stays in the address only where the browser keeps nothing
    history.replaceState(null, "", held.safe ? "#key=" + key : `#${key}.${token}`);
    $("rp-name").textContent = own.name || key.slice(0, 8);
    $("rp-since").textContent = T("Key {key}, proven on {date}.").replace("{key}", key.slice(0, 8)).replace("{date}", when(own.since, { dateStyle: "long" }));
    fill(own);
    say("rp-saved", "", "");
    say("rp-dropped", "", "");
    $("rp-page").href = document.querySelector(".pg-brand").href + "#node=" + key;
    $("rp-forgets").hidden = held.safe;
    $("rp-link").value = `${location.origin}${location.pathname}#${key}.${token}`;
    $("rp-leave").open = false;
    show("rp-own");
    $("rp-sheet").focus();
  }

  const fields = () => [...$("rp-form").elements].filter((field) => field.name);
  function fill({ sheet, state }) {
    for (const field of fields()) field.value = sheet?.[field.name] ?? "";
    put("rp-reported", state === "reported" ? T("Someone reported this description. It is hidden until we have checked it; you can correct it meanwhile.") : "");
    $("rp-see").hidden = !sheet || state === "reported" || !held.shown;
  }

  /** Runs what a button asks; a refusal is said beside it. */
  const act = (button, state, work) => async (event) => {
    event.preventDefault();
    $(button).disabled = true;
    try {
      await work();
    } catch (error) {
      if (error.status === 401 && held?.token) lost(held.key, held.token);
      else say(state, "error", error.status === 400 ? T("One of the values is not accepted.") : error.message);
    }
    $(button).disabled = false;
  };

  $("rp-search").addEventListener("submit", async (event) => {
    event.preventDefault();
    await search();
    $("rp-found").querySelector("input")?.focus();        // read out, and the keyboard of a phone closes
  });
  $("rp-q").addEventListener("input", () => choices([]));
  $("rp-pick").addEventListener("submit", act("rp-claim", "rp-note", async () => {
    say("rp-note", "", "");
    try {
      await claim(new FormData($("rp-pick")).get("key"));
    } catch (error) {
      throw error.status === 400 ? new Error(T("Only a repeater or a room can be proven here.")) : error;
    }
  }));
  $("rp-renew").addEventListener("click", act("rp-renew", "rp-state", () => claim(held.key)));
  $("rp-next").addEventListener("click", () => open(held.key, held.token));
  $("rp-form").addEventListener("submit", act("rp-save", "rp-saved", async () => {
    const sheet = {};
    for (const field of fields()) {
      const value = field.value.trim();
      // shortcut: a browser set to English drops the comma of 12,5 as it is typed; text fields, if such heights get published
      if (value) sheet[field.name] = field.type === "number" ? Number(value) : value;
    }
    say("rp-saved", "wait", T("Saving…"));
    const own = await call(`${API}/${held.key}/sheet?lang=${PAGE_LANG}`, held.token, sheet);
    fill(own);
    say("rp-saved", "done", !own.sheet ? T("The description is deleted.") : own.state === "reported" ? T("Saved. It stays hidden until we have checked it.")
      : held.shown ? T("Saved. Everyone can read it.") : T("Saved. It will show once the site follows this repeater in Belgium."));
  }));
  $("rp-drop").addEventListener("click", act("rp-drop", "rp-dropped", async () => {
    await call(`${API}/${held.key}`, held.token, undefined, "DELETE");
    forget(held.key, held.token);
    document.dispatchEvent(new CustomEvent("rp-given-up", { detail: held.key }));        // what the 3D scanner keeps here goes too
    history.replaceState(null, "", location.pathname);
    find("", "done", T("You gave this repeater up."));
  }));

  for (const button of document.querySelectorAll("[data-go]")) button.addEventListener("click", () => go(Number(button.dataset.go)));
  for (const button of document.querySelectorAll("[data-other]")) button.addEventListener("click", () => {
    history.replaceState(null, "", location.pathname);
    find();
    $("rp-q").focus();
  });
  for (const button of document.querySelectorAll("[data-copy]")) {
    const words = button.textContent, source = $(button.dataset.copy);
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(source.value ?? source.textContent);
        button.textContent = T("Copied");
        setTimeout(() => { button.textContent = words; }, 2000);
      } catch (error) { if (source.select) source.select(); else getSelection().selectAllChildren(source); }
    });
  }
  // the request lives in the address: it follows a change of language
  for (const link of document.querySelectorAll(".pg-band nav a")) link.addEventListener("click", () => { link.hash = location.hash; });
  $("rp-share").hidden = !navigator.share;
  $("rp-share").addEventListener("click", () => navigator.share({ url: $("rp-link").value }).catch(() => {}));

  function route() {
    clearTimeout(timer);
    const [, id, token] = /^#([0-9a-f]{16}|[0-9a-f]{64})\.([\w-]{43})$/.exec(location.hash) || [];
    if (id) return id.length === 16 ? watch(id, token) : open(id, token);
    const key = (/^#key=([0-9a-f]{64})$/i.exec(location.hash) || [])[1]?.toLowerCase(), own = mine().find((r) => r.key === key);
    return own ? open(key, own.token) : find(key);
  }
  addEventListener("hashchange", route);
  route();
})();
