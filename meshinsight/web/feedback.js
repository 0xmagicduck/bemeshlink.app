/* Ideas and bugs board: one page, no account. The list is loaded whole and filtered here;
   the field at the top searches first, so a duplicate becomes a vote. */
(function () {
  "use strict";
  const T = (s) => FB_MESSAGES[s] || s;
  const fmt = (s, values) => s.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  const $ = (id) => document.getElementById(id);
  const lang = document.documentElement.lang;
  const API = "/api/v1/feedback";
  const STAGES = ["new", "planned", "doing", "done"];
  const STAGE = {new: T("Received"), planned: T("Planned"), doing: T("In progress"), done: T("Shipped"), declined: T("Declined")};
  const STAGE_HELP = {
    new: T("Everyone can read it, vote for it and add what they know."),
    planned: T("It will be done. The answer says when, if we know."),
    doing: T("Someone is working on it."),
    done: T("It is live on the site."),
  };
  const KIND = {idea: T("Idea"), bug: T("Bug")};
  const ERRORS = {
    400: T("Check the text: a title takes 4 to 120 characters, a message up to 4,000."),
    404: T("This post is no longer there."),
    429: T("Too many posts from this connection. Try again later."),
  };
  const TITLE_MIN = 4;
  const app = $("content"), pane = $("fb-pane"), list = $("fb-list"), q = $("fb-q");
  const state = {items: [], owner: false, stage: null, kind: "", sort: "votes", loaded: 0};
  let current = null;     // the open post: {item, events}
  let token = stored("fb-owner");

  function stored(key, value) {
    try {
      if (value === undefined) return localStorage.getItem(key) || "";
      if (value) localStorage.setItem(key, value); else localStorage.removeItem(key);
    } catch (error) { /* storage may be disabled */ }
    return value || "";
  }

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value == null || value === false) continue;
      if (key === "class") el.className = value;
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (key in el) el[key] = value;
      else el.setAttribute(key, value === true ? "" : value);
    }
    el.append(...kids.flat(2).filter((kid) => kid != null && kid !== false));
    return el;
  }

  function flash(message) {
    const el = $("fb-flash");
    el.textContent = message;
    el.hidden = false;
    clearTimeout(flash.timer);
    flash.timer = setTimeout(() => { el.hidden = true; }, 6000);
  }

  async function call(path, body, method = body ? "POST" : "GET") {
    const headers = {};
    if (token) headers.Authorization = "Bearer " + token;
    if (body) headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await fetch(API + path, {method, headers, body: body && JSON.stringify(body), cache: "no-store"});
    } catch (error) {
      throw new Error(T("No connection. Check your network and try again."));
    }
    if (response.status === 401 && token) {
      lock();
      throw new Error(T("Owner token refused."));
    }
    if (!response.ok) throw new Error(ERRORS[response.status] || T("The board is unavailable. Try again in a moment."));
    return response.json();
  }

  /* ---------------------------------------------------------------- small pieces */
  const relative = new Intl.RelativeTimeFormat(lang, {numeric: "auto"});
  const absolute = new Intl.DateTimeFormat(lang, {dateStyle: "long", timeStyle: "short"});
  function when(ts) {
    const s = ts - Date.now() / 1000, a = Math.abs(s);
    const [n, unit] = a < 3600 ? [s / 60, "minute"] : a < 86400 ? [s / 3600, "hour"] : a < 2592000 ? [s / 86400, "day"]
      : a < 31536000 ? [s / 2592000, "month"] : [s / 31536000, "year"];
    return h("time", {dateTime: new Date(ts * 1000).toISOString(), title: absolute.format(ts * 1000)},
      a < 60 ? T("just now") : relative.format(Math.round(n), unit));
  }

  const comments = (n) => n === 1 ? T("1 comment") : fmt(T("{n} comments"), {n});
  const kindMark = (kind) => h("span", {class: "fb-kind is-" + kind}, h("i", {"aria-hidden": "true"}), KIND[kind]);

  /* Four pips, one per stop of the path: the shape says how far a post has travelled. */
  function stageMark(status) {
    const at = STAGES.indexOf(status);
    return h("span", {class: "fb-stage is-" + status},
      h("span", {class: "fb-pips", "aria-hidden": "true"}, STAGES.map((_, i) => h("i", {class: i <= at ? "on" : ""}))), STAGE[status]);
  }

  function path(status) {
    const stops = status === "declined" ? ["new", "declined"] : STAGES;
    const at = stops.indexOf(status);
    return h("ol", {class: "fb-path", "aria-label": T("Where this post stands")}, stops.map((stop, i) =>
      h("li", {class: (i < at ? "is-past" : i === at ? "is-now" : "is-next") + (stop === "declined" ? " is-declined" : ""),
               "aria-current": i === at ? "step" : null, style: "--i:" + i}, STAGE[stop])));
  }

  function rich(value) {
    const out = [], link = /https?:\/\/[^\s<>"']*[^\s<>"'.,;:!?)\]]/g;
    let last = 0, match;
    while ((match = link.exec(value))) {
      out.push(value.slice(last, match.index), h("a", {href: match[0], rel: "nofollow noopener ugc", target: "_blank"}, match[0]));
      last = link.lastIndex;
    }
    out.push(value.slice(last));
    return out;
  }

  function voteLabel(item) {
    return fmt(item.votes === 1 ? T("Vote for “{title}”, 1 vote") : T("Vote for “{title}”, {n} votes"), {title: item.title, n: item.votes});
  }

  function voteButton(item, wide) {
    return h("button", {type: "button", class: "fb-vote" + (wide ? " is-wide" : ""), "data-vote": item.id,
                        "aria-pressed": String(item.voted), "aria-label": wide ? null : voteLabel(item), onclick: () => vote(item)},
      h("i", {"aria-hidden": "true"}), h("b", null, String(item.votes)),
      wide && h("span", null, item.kind === "bug" ? T("I have this bug too") : T("I want this too")));
  }

  async function vote(item) {
    const on = !item.voted;
    const paint = () => document.querySelectorAll(`[data-vote="${item.id}"]`).forEach((button) => {
      button.setAttribute("aria-pressed", String(item.voted));
      button.querySelector("b").textContent = item.votes;
      if (button.hasAttribute("aria-label")) button.setAttribute("aria-label", voteLabel(item));
    });
    item.voted = on;
    item.votes += on ? 1 : -1;
    paint();
    try {
      Object.assign(item, await call(`/${item.id}/vote`, {on}));
    } catch (error) {
      item.voted = !on;
      item.votes += on ? -1 : 1;
      flash(error.message);
    }
    paint();
  }

  /* ---------------------------------------------------------------- list */
  const fold = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

  function shown() {
    const rows = state.items.filter((item) => !state.kind || item.kind === state.kind);
    const words = fold(q.value).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
    const strong = words.filter((word) => word.length > 2);
    const wanted = strong.length ? strong : words;
    if (!wanted.length) {
      const order = {votes: (a, b) => b.votes - a.votes || b.created - a.created, recent: (a, b) => b.created - a.created,
                     active: (a, b) => b.updated - a.updated}[state.sort];
      return rows.filter((item) => state.stage ? item.status === state.stage : item.status !== "done" && item.status !== "declined").sort(order);
    }
    // a search looks through every stage: the idea may already be shipped, or declined with a reason
    const score = new Map(rows.map((item) => {
      const hay = fold(item.title + " " + item.body);
      return [item, wanted.filter((word) => hay.includes(word)).length];
    }));
    return rows.filter((item) => score.get(item) >= Math.ceil(wanted.length / 2))
      .sort((a, b) => score.get(b) - score.get(a) || b.votes - a.votes);
  }

  function renderList() {
    const rows = shown(), asking = q.value.trim();
    const here = location.hash.slice(1);
    list.replaceChildren(...rows.map((item) => h("li", {class: "fb-row" + (item.hidden ? " is-hidden" : "")},
      voteButton(item),
      h("a", {class: "fb-open", href: "#" + item.id, "aria-current": String(item.id) === here ? "true" : null},
        h("span", {class: "fb-title"}, item.title),
        h("span", {class: "fb-meta"}, kindMark(item.kind), stageMark(item.status),
          item.comments ? h("span", null, comments(item.comments)) : null,
          item.hidden ? h("span", {class: "fb-flag"}, T("Hidden")) : null, when(state.sort === "active" ? item.updated : item.created))))));
    const empty = $("fb-empty");
    empty.hidden = rows.length > 0;
    empty.textContent = !state.loaded ? state.failed || T("Loading the posts…")
      : asking ? T("Nothing like it yet. Post it: you will be the first.")
      : state.items.length ? T("Nothing at this stage.") : T("No post yet. Write the first one in the field above.");
    $("fb-propose").hidden = asking.length < TITLE_MIN;
    const pool = state.items.filter((item) => !state.kind || item.kind === state.kind);
    $("fb-stages").replaceChildren(...[...STAGES, "declined"].map((stage) =>
      h("button", {type: "button", class: "is-" + stage, "aria-pressed": String(state.stage === stage), disabled: !!asking,
                   onclick: () => { state.stage = state.stage === stage ? null : stage; renderList(); }},
        h("b", null, state.loaded ? String(pool.filter((item) => item.status === stage).length) : "–"), h("span", null, STAGE[stage]))));
  }

  async function load() {
    try {
      const data = await call("");
      state.items = data.items;
      state.owner = data.owner;
      state.loaded = Date.now();
    } catch (error) {
      state.failed = error.message;
      if (state.loaded) flash(error.message);
      else setTimeout(load, 30000);       // nothing on the page yet: the list says why, and tries again
    }
    document.documentElement.toggleAttribute("data-owner", state.owner);
    $("fb-lock").hidden = !state.owner;
    $("fb-owner").hidden = state.owner;
    renderList();
  }

  /* ---------------------------------------------------------------- pane: welcome, post, new post */
  function welcome() {
    current = null;
    pane.replaceChildren(h("div", {class: "fb-slab"},
      h("h2", null, T("How a post travels")),
      h("p", null, T("Like a packet on the mesh, every idea and every bug hops from one stop to the next. You see each hop, and who made it."))),
      h("div", {class: "fb-body"},
        h("ol", {class: "fb-legend"}, STAGES.map((stage) => h("li", null, h("b", null, stageMark(stage)), h("span", null, STAGE_HELP[stage])))),
        h("p", {class: "fb-note"}, stageMark("declined"), " ", T("It will not be done, and the answer says why."))));
  }

  function field(label, control, hint) {
    const id = "fb-f" + (field.n = (field.n || 0) + 1);
    control.id = id;
    return h("div", {class: "fb-field"}, h("label", {htmlFor: id}, label), control, hint && h("p", {class: "fb-hint"}, hint));
  }

  const nameField = () => field(T("Your name (optional)"),
    h("input", {type: "text", name: "author", maxLength: 40, autocomplete: "nickname", value: stored("fb-name")}));

  function busy(form, on) {
    for (const control of form.querySelectorAll("button, input, textarea")) control.disabled = on;
  }

  function composer(kind) {
    current = null;
    const title = h("input", {type: "text", name: "title", required: true, minLength: TITLE_MIN, maxLength: 120, value: q.value.trim()});
    const details = h("textarea", {name: "body", rows: 7, maxLength: 4000});
    const trap = h("input", {type: "text", name: "website", tabIndex: -1, autocomplete: "off"});
    const error = h("p", {class: "fb-error", role: "alert", hidden: true});
    const form = h("form", {class: "fb-form", onsubmit: async (event) => {
      event.preventDefault();
      const data = new FormData(form);
      busy(form, true);
      try {
        const item = await call("", {kind, title: data.get("title"), body: data.get("body"), author: data.get("author"), website: data.get("website")});
        stored("fb-name", data.get("author").trim());
        state.items.unshift(item);
        q.value = "";
        renderList();
        location.hash = item.id;
      } catch (failure) {
        busy(form, false);
        error.textContent = failure.message;
        error.hidden = false;
      }
    }},
      field(T("Title"), title),
      field(T("Details"), details, kind === "bug"
        ? T("What you did, what you expected, what happened instead. Name the phone or the browser.")
        : T("What it would change for you, and when you would use it.")),
      nameField(),
      h("div", {class: "fb-trap", "aria-hidden": "true"}, h("label", null, "Website", trap)),
      error,
      h("div", {class: "fb-actions"},
        h("button", {type: "submit", class: "pg-btn is-primary"}, kind === "bug" ? T("Post the bug") : T("Post the idea")),
        h("a", {class: "pg-btn", href: "#"}, T("Cancel"))),
      h("p", {class: "fb-hint"}, T("Your post is public as soon as you send it.")));
    pane.replaceChildren(
      h("a", {class: "fb-back", href: "#"}, T("All posts")),
      h("div", {class: "fb-slab"},
        h("div", {class: "fb-seg is-dark", role: "group", "aria-label": T("Kind of post")}, ["idea", "bug"].map((k) =>
          h("button", {type: "button", "aria-pressed": String(k === kind), onclick: () => { q.value = title.value; location.hash = "new-" + k; }}, KIND[k]))),
        h("h2", null, kind === "bug" ? T("Report a bug") : T("Suggest an idea"))),
      h("div", {class: "fb-body"}, form));
    (title.value ? details : title).focus();
  }

  function eventRow(item, event) {
    const hide = state.owner && !event.owner && h("button", {type: "button", class: "fb-link", onclick: () =>
      manage(`/${item.id}/events/${event.id}/manage`, {hidden: !event.hidden})}, event.hidden ? T("Show again") : T("Hide"));
    const drop = state.owner && !event.owner && h("button", {type: "button", class: "fb-link", onclick: () => {
      if (confirm(T("Delete this comment for good?"))) manage(`/${item.id}/events/${event.id}`, null, "DELETE");
    }}, T("Delete for good"));
    if (event.kind === "status") {
      return h("li", {class: "fb-event is-status is-" + event.status},
        h("p", {class: "fb-who"}, h("b", null, event.author), " ", fmt(T("moved it to {stage}"), {stage: STAGE[event.status]}), " ", when(event.ts)),
        event.body && h("div", {class: "fb-text"}, rich(event.body)));
    }
    return h("li", {class: "fb-event" + (event.owner ? " is-owner" : "") + (event.hidden ? " is-hidden" : "")},
      h("p", {class: "fb-who"}, h("b", null, event.author || T("Anonymous")), " ", when(event.ts), " ", hide, " ", drop),
      h("div", {class: "fb-text"}, rich(event.body)));
  }

  async function erase(item) {
    if (!confirm(T("Delete this post, its votes and its comments for good?"))) return;
    try {
      await call("/" + item.id, null, "DELETE");
      state.items = state.items.filter((other) => other.id !== item.id);
      renderList();
      location.hash = "";
    } catch (error) {
      flash(error.message);
    }
  }

  async function manage(path, body, method) {
    try {
      current = await call(path, body, method);
      const at = state.items.findIndex((item) => item.id === current.item.id);
      if (at >= 0) state.items[at] = current.item;
      renderList();
      renderPost();
    } catch (error) {
      flash(error.message);
    }
  }

  function renderPost() {
    const {item, events} = current;
    const message = h("textarea", {name: "body", rows: 4, maxLength: 4000, required: !state.owner});
    const error = h("p", {class: "fb-error", role: "alert", hidden: true});
    const stages = state.owner && h("fieldset", {class: "fb-move"}, h("legend", null, T("Move to")),
      [...STAGES, "declined"].map((stage) => h("label", null,
        h("input", {type: "radio", name: "status", value: stage, checked: stage === item.status}), STAGE[stage])));
    const form = h("form", {class: "fb-form", onsubmit: async (event) => {
      event.preventDefault();
      const data = new FormData(form);
      const status = data.get("status");
      if (state.owner && status === item.status && !data.get("body").trim()) return;
      busy(form, true);
      try {
        if (state.owner && status !== item.status) current = await call(`/${item.id}/manage`, {status, note: data.get("body")});
        else current = await call(`/${item.id}/comments`, {body: data.get("body"), author: data.get("author") || ""});
        if (!state.owner) stored("fb-name", data.get("author").trim());
        Object.assign(item, current.item);
        current.item = item;
        renderList();
        renderPost();
      } catch (failure) {
        busy(form, false);
        error.textContent = failure.message;
        error.hidden = false;
      }
    }},
      field(state.owner ? T("Answer as the owner") : T("Add a comment"), message),
      state.owner ? stages : nameField(),
      error,
      h("div", {class: "fb-actions"}, h("button", {type: "submit", class: "pg-btn is-primary"}, state.owner ? T("Publish") : T("Post the comment"))));
    pane.replaceChildren(
      h("a", {class: "fb-back", href: "#"}, T("All posts")),
      h("article", null,
        h("header", {class: "fb-slab"},
          h("p", {class: "fb-ref"}, kindMark(item.kind), h("span", null, fmt(T("No. {id}"), {id: item.id})), item.hidden && h("span", {class: "fb-flag"}, T("Hidden"))),
          h("h2", null, item.title),
          path(item.status)),
        h("div", {class: "fb-body"},
          h("div", {class: "fb-first"},
            voteButton(item, true),
            h("p", {class: "fb-who"}, fmt(T("Posted by {name}"), {name: item.author || T("Anonymous")}), " ", when(item.created))),
          item.body && h("div", {class: "fb-text"}, rich(item.body)),
          events.length ? h("ol", {class: "fb-timeline"}, events.map((event) => eventRow(item, event))) : null,
          state.owner && h("div", {class: "fb-actions fb-owner-tools"},
            h("button", {type: "button", class: "pg-btn", onclick: () => manage(`/${item.id}/manage`, {hidden: !item.hidden})},
              item.hidden ? T("Show the post again") : T("Hide the post")),
            h("button", {type: "button", class: "pg-btn", onclick: () => manage(`/${item.id}/manage`, {kind: item.kind === "bug" ? "idea" : "bug"})},
              item.kind === "bug" ? T("File as an idea") : T("File as a bug")),
            h("button", {type: "button", class: "pg-btn", onclick: () => erase(item)}, T("Delete for good"))),
          form)));
  }

  async function post(id) {
    const known = state.items.find((item) => item.id === id);
    if (!current || current.item.id !== id) {
      current = known ? {item: known, events: []} : null;
      if (current) renderPost();
      else pane.replaceChildren(h("div", {class: "fb-body"}, h("p", {class: "fb-empty"}, T("Loading the posts…"))));
    }
    try {
      const data = await call("/" + id);
      if (location.hash.slice(1) !== String(id)) return;
      current = {item: known ? Object.assign(known, data.item) : data.item, events: data.events};
      renderPost();
    } catch (error) {
      current = null;
      pane.replaceChildren(h("a", {class: "fb-back", href: "#"}, T("All posts")),
        h("div", {class: "fb-body"}, h("p", {class: "fb-empty"}, error.message)));
    }
  }

  /* ---------------------------------------------------------------- wiring */
  function route() {
    const hash = location.hash.slice(1);
    const fresh = /^new-(idea|bug)$/.exec(hash);
    app.dataset.view = hash ? "pane" : "list";
    if (fresh) composer(fresh[1]);
    else if (/^\d{1,12}$/.test(hash)) post(Number(hash));
    else welcome();
    for (const link of list.querySelectorAll(".fb-open")) {
      if (link.getAttribute("href") === "#" + hash) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
    if (matchMedia("(max-width: 899px)").matches) {
      scrollTo(0, 0);
      if (hash && !fresh) pane.focus({preventScroll: true});
    }
  }

  function lock() {
    token = stored("fb-owner", "");
    load().then(route);
  }

  q.addEventListener("input", renderList);
  $("fb-ask").addEventListener("submit", (event) => event.preventDefault());
  $("fb-propose").addEventListener("click", (event) => {
    const kind = event.target.dataset.new;
    if (kind) location.hash = "new-" + kind;
  });
  $("fb-kinds").addEventListener("click", (event) => {
    if (event.target.dataset.kind === undefined) return;
    state.kind = event.target.dataset.kind;
    for (const button of $("fb-kinds").children) button.setAttribute("aria-pressed", String(button === event.target));
    renderList();
  });
  $("fb-sort").addEventListener("change", (event) => { state.sort = event.target.value; renderList(); });
  $("fb-lock").addEventListener("click", lock);
  $("fb-unlock").addEventListener("submit", async (event) => {
    event.preventDefault();
    token = stored("fb-owner", $("fb-token").value.trim());
    $("fb-token").value = "";
    await load();
    if (state.owner) {
      $("fb-sort").value = state.sort = "recent";
      renderList();
      route();
    }
  });
  addEventListener("hashchange", route);
  addEventListener("keydown", (event) => {
    if (event.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
      event.preventDefault();
      q.focus();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && Date.now() - state.loaded > 60000) load();
  });
  renderList();
  load().then(route);
})();
