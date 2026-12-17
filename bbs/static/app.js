"use strict";
(() => {
  const screen = document.getElementById("screen");
  const statusLine = document.getElementById("status");
  const cmd = document.getElementById("cmd");
  const views = { accueil: home, annonces: () => list("news", "Annonces"), tableau: () => list("board", "Tableau de messages"), meteo, flux, radio, admin };
  const pages = { news: 1, board: 1 };

  // DOM helpers: text only, never innerHTML with data.
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (key === "on") Object.entries(value).forEach(([ev, fn]) => node.addEventListener(ev, fn));
      else node.setAttribute(key, value);
    }
    for (const child of children.flat()) if (child != null) node.append(child);
    return node;
  }
  function show(...nodes) { screen.replaceChildren(...nodes); }

  async function api(path, options = {}) {
    const init = { credentials: "same-origin", headers: {}, ...options };
    if (options.body !== undefined) {
      init.method = "POST";
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }
    const res = await fetch(path, init);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(data.error || `erreur ${res.status}`), { status: res.status });
    return data;
  }

  const when = ts => new Date(ts * 1000).toLocaleString("fr-BE", { dateStyle: "short", timeStyle: "short" });
  const num = id => "#" + String(id).padStart(3, "0");

  function post(item, actions) {
    return el("li", {},
      el("span", { class: "meta" }, `${num(item.id)} · ${when(item.created)} · ${item.kind === "news" ? "annonce" : "message"} · ${item.source}`),
      el("span", { class: "body" }, item.body),
      actions || null);
  }

  async function home() {
    const data = await api("/api/posts?page=1");
    show(
      el("h2", {}, "Bienvenue"),
      el("p", {}, "Tableau d'affichage du réseau MeshCore belge. Lisez ici ou depuis votre radio, en message direct au contact « BeMeshLink BBS »."),
      el("p", { class: "muted" }, "Touches : 1 accueil, 2 annonces, 3 tableau, 4 météo, 5 flux, 6 radio. Tapez READ <n> pour ouvrir un message."),
      el("h2", {}, "Derniers messages"),
      data.items.length ? el("ol", { class: "posts" }, data.items.slice(0, 5).map(i => post(i))) : el("p", { class: "muted cursor" }, "Rien pour l'instant"));
  }

  async function list(kind, title) {
    const page = pages[kind];
    const data = await api(`/api/posts?kind=${kind}&page=${page}`);
    const nav = el("p", {},
      page > 1 ? el("button", { type: "button", on: { click: () => { pages[kind]--; route(); } } }, "< Plus récents") : null,
      data.more ? el("button", { type: "button", on: { click: () => { pages[kind]++; route(); } } }, "Plus anciens >") : null);
    show(el("h2", {}, `${title} · page ${page}`),
      data.items.length ? el("ol", { class: "posts" }, data.items.map(i => post(i))) : el("p", { class: "muted cursor" }, "Aucun message"),
      nav);
  }

  async function read(id) {
    try {
      const item = await api(`/api/posts/${id}`);
      show(el("h2", {}, `Message ${num(item.id)}`), el("ol", { class: "posts" }, post(item)));
    } catch {
      show(el("h2", {}, "Erreur"), el("p", { class: "warn" }, `Message ${id} introuvable.`));
    }
  }

  async function meteo() {
    const data = await api("/api/meteo");
    const round = n => Math.round(n);
    show(el("h2", {}, "Météo"),
      data.cities.length ? el("dl", {}, data.cities.flatMap(c => [
        el("dt", {}, c.name),
        el("dd", {}, `${round(c.temp)}°C, ${c.sky}, vent ${round(c.wind)} km/h · aujourd'hui ${round(c.tmin)} à ${round(c.tmax)}°C, pluie ${round(c.rain)} mm`)]))
        : el("p", { class: "muted cursor" }, "Météo pas encore chargée"),
      el("p", { class: "muted" }, "Par radio : METEO <ville>. Données ", el("a", { href: "https://open-meteo.com/", rel: "noopener noreferrer" }, "Open-Meteo.com"), " (CC BY 4.0), actualisées toutes les 30 minutes."));
  }

  async function flux() {
    const data = await api("/api/rss");
    show(el("h2", {}, "Flux : MeshCore, RTBF, VRT"),
      data.items.length ? el("ol", { class: "posts" }, data.items.map(i => el("li", {},
        el("span", { class: "meta" }, `${i.source}${i.ts ? " · " + when(i.ts) : ""}`),
        i.link ? el("a", { href: i.link, rel: "noopener noreferrer nofollow" }, i.title) : el("span", { class: "body" }, i.title))))
        : el("p", { class: "muted cursor" }, "Flux pas encore chargés"),
      el("p", { class: "muted" }, "Titres seulement, relus toutes les 30 minutes. Par radio : RSS [meshcore|rtbf|vrt] [page]."));
  }

  function radio() {
    show(
      el("h2", {}, "Depuis une radio MeshCore"),
      el("p", {}, "Envoyez un message direct au contact « BeMeshLink BBS ». Il ne répond qu'en message direct, jamais sur un canal."),
      el("dl", {},
        el("dt", {}, "MENU"), el("dd", {}, "la liste des commandes"),
        el("dt", {}, "NEWS [page]"), el("dd", {}, "les derniers messages, 3 par page"),
        el("dt", {}, "READ <n> [partie]"), el("dd", {}, "lire le message n ; les longs messages sont découpés en parties"),
        el("dt", {}, "POST <texte>"), el("dd", {}, "proposer un message public, puis OUI pour confirmer"),
        el("dt", {}, "METEO [ville]"), el("dd", {}, "la météo, Bruxelles par défaut (noms FR ou NL)"),
        el("dt", {}, "RSS [source] [page]"), el("dd", {}, "les derniers titres, 2 par page ; source : meshcore, rtbf ou vrt")),
      el("p", { class: "muted" }, "Les messages postés par radio sont publics. Les réponses sont courtes : 150 octets au plus."));
  }

  async function admin() {
    let state;
    try {
      state = await api("/api/admin/state");
    } catch (err) {
      if (err.status !== 401) throw err;
      const form = el("form", { on: { submit: async ev => {
        ev.preventDefault();
        try { await api("/api/admin/login", { body: { password: form.password.value } }); route(); }
        catch (e) { msg.textContent = e.message; }
      } } },
        el("label", { for: "password" }, "Mot de passe"),
        el("input", { id: "password", name: "password", type: "password", autocomplete: "current-password", required: "" }),
        el("button", { type: "submit" }, "Entrer"));
      const msg = el("p", { class: "warn", role: "alert" });
      show(el("h2", {}, "Administration"), form, msg);
      form.password.focus();
      return;
    }
    const act = (path, body = {}) => async () => {
      try { await api(path, { body }); route(); } catch (e) { alert(e.message); }
    };
    const r = state.radio;
    const radioState = r.mode === "simulated" ? "radio SIMULÉE (liaison réelle non validée)" : `radio ${r.state}`;
    const published = await api("/api/posts?page=1");
    const news = el("textarea", { id: "news", maxlength: "2000", "aria-label": "Texte de l'annonce" });
    show(
      el("h2", {}, "Radio"),
      el("p", {}, `${radioState} · réponses ${r.replies === "on" ? "ACTIVES" : "COUPÉES"}`),
      el("p", {},
        el("button", { type: "button", class: r.replies === "on" ? "danger" : "", on: { click: act("/api/admin/radio", { replies: r.replies === "on" ? "off" : "on" }) } },
          r.replies === "on" ? "Couper les réponses radio" : "Réactiver les réponses radio"),
        el("button", { type: "button", on: { click: () => confirm("Envoyer un advert flood sur le réseau ?") && act("/api/admin/advert")() } }, "Envoyer un advert")),
      el("h2", {}, `Modération · ${state.pending.length} en attente`),
      state.pending.length ? el("ol", { class: "posts" }, state.pending.map(p => post(p, el("div", {},
        el("span", { class: "meta" }, `expéditeur radio ${p.sender || "?"}…`),
        el("button", { type: "button", on: { click: act(`/api/admin/posts/${p.id}/publish`) } }, "Publier"),
        el("button", { type: "button", class: "danger", on: { click: act(`/api/admin/posts/${p.id}/reject`) } }, "Refuser"))))) : el("p", { class: "muted" }, "Rien à modérer."),
      el("h2", {}, "Nouvelle annonce"),
      news,
      el("button", { type: "button", on: { click: () => news.value.trim() && act("/api/admin/news", { body: news.value })() } }, "Publier l'annonce"),
      el("h2", {}, "Publiés"),
      el("ol", { class: "posts" }, published.items.map(p => post(p,
        el("button", { type: "button", class: "danger", on: { click: () => confirm(`Supprimer ${num(p.id)} ?`) && act(`/api/admin/posts/${p.id}/delete`)() } }, "Supprimer")))),
      el("p", {}, el("button", { type: "button", on: { click: act("/api/admin/logout") } }, "Se déconnecter")));
  }

  async function route() {
    const hash = location.hash.slice(1) || "accueil";
    const match = hash.match(/^msg-(\d+)$/);
    document.querySelectorAll("nav a").forEach(a => a.toggleAttribute("aria-current", a.getAttribute("href") === `#${hash}`));
    document.querySelectorAll("nav a[aria-current]").forEach(a => a.setAttribute("aria-current", "page"));
    try {
      if (match) await read(match[1]);
      else await (views[hash] || home)();
    } catch (err) {
      show(el("h2", {}, "Erreur"), el("p", { class: "warn" }, err.message));
    }
  }

  async function health() {
    try {
      const h = await api("/healthz");
      const radioText = h.radio.mode === "simulated" ? "radio simulée" : h.radio.state === "connected" ? "radio en ligne" : "radio hors ligne";
      statusLine.textContent = `web en ligne · ${radioText}${h.radio.replies === "off" ? " · réponses coupées" : ""}`;
    } catch {
      statusLine.textContent = "serveur injoignable";
    }
  }

  function command(text) {
    const [word, arg] = text.trim().split(/\s+/, 2);
    const w = (word || "").toUpperCase();
    const keys = { 1: "accueil", 2: "annonces", 3: "tableau", 4: "meteo", 5: "flux", 6: "radio", A: "admin", METEO: "meteo", "MÉTÉO": "meteo", RSS: "flux", FLUX: "flux", ACCUEIL: "accueil", NEWS: "tableau", ANNONCES: "annonces", TABLEAU: "tableau", RADIO: "radio", MENU: "accueil", AIDE: "radio", HELP: "radio", ADMIN: "admin" };
    if (w === "READ" && /^\d+$/.test(arg || "")) location.hash = `msg-${arg}`;
    else if (keys[w]) location.hash = keys[w];
    else show(el("h2", {}, "?"), el("p", { class: "warn" }, `Commande inconnue : ${text}. Tapez AIDE.`));
  }

  document.getElementById("prompt").addEventListener("submit", ev => {
    ev.preventDefault();
    if (cmd.value.trim()) command(cmd.value);
    cmd.value = "";
  });
  document.addEventListener("keydown", ev => {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName)) {
      if (ev.key === "Escape") document.activeElement.blur();
      return;
    }
    const link = document.querySelector(`nav a[data-key="${ev.key.toLowerCase()}"]`);
    if (link) { ev.preventDefault(); location.hash = link.getAttribute("href").slice(1); screen.focus(); }
    else if (ev.key === "/" || ev.key === ":") { ev.preventDefault(); cmd.focus(); }
  });
  window.addEventListener("hashchange", route);
  route();
  health();
  setInterval(health, 30000);
})();
