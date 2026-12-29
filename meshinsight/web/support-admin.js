// The inbox of /admin: requests of the visitors (support.py), and the AI agents who answer them (team/), where there are some.
// Uses the helpers of compute-admin.js, loaded before it.
// Everything a visitor wrote goes through textContent; nothing here ever builds HTML from text.
{
  const POLL_MS = 15000;      // a slower clock than the workers': /admin allows 90 requests a minute
  const languages = {fr: "Français", nl: "Néerlandais", en: "Anglais"};
  const agents = {lotte: "Lotte", bram: "Bram", ines: "Inès", victor: "Victor", nora: "Nora"};
  const authors = {visitor: "Visiteur", human: "Vous", note: "Note interne", user: "Visiteur", assistant: "Merle"};
  const closers = {visitor: "par le visiteur", human: "par vous", agent: "par l’équipe", time: "après un long silence"};
  const states = {waiting: ["Attend votre réponse", "warn"], team: ["Chez l’équipe", "busy"], answered: ["Répondue", "ok"], closed: ["Fermée", "off"]};
  // why the team left a request to the owner, and why one waits for the team
  const reasons = {person: "la personne veut un humain", legal: "question juridique", security: "question de sécurité", proof: "propriété à prouver",
    unsure: "l’équipe n’a pas de réponse sûre", limit: "limite de l’équipe atteinte"};
  const delays = {busy: "tous les agents sont pris", budget: "budget atteint", error: "erreur, nouvel essai plus tard", pause: "équipe en pause"};
  // what an agent asks Merle for, in the words of the public page (support.js: ASKED)
  const asked = {area_state: "les scores", incidents: "les pannes", hour: "une heure passée", find_relays: "les répéteurs", relay: "la fiche d’un répéteur",
    weak_points: "les points faibles", between_areas: "ce que les provinces entendent les unes des autres", traffic: "le trafic", reach: "la couverture d’un lieu",
    tropo: "la prévision tropo", compare: "les chiffres d’avant"};
  // why a letter stayed in the mailbox (team/mail.py), several to a line
  const leftovers = [["de votre correspondance", ["reply", "handled", "own"]], ["automatiques ou de listes", ["auto", "bulk", "list", "robot", "bounce", "report"]],
    ["d’un expéditeur non vérifié", ["unverified"]], ["juridiques", ["legal"]], ["sans rapport", ["unrelated"]], ["indésirables", ["unwanted"]], ["en copie", ["copy"]],
    ["au-delà des limites", ["many", "blocked", "too_many", "full"]]];
  // why no call is taken (team/phone.py)
  const shuts = {busy: "en communication", pause: "fermé, l’équipe est en pause", budget: "fermé, sa part du budget est dépensée", minutes: "fermé, les minutes du mois sont épuisées", error: "fermé, la base de données ne répond pas"};
  const box = $("#thread-text");
  const written = new Map();  // thread id → text not sent yet
  const drafted = new Set();  // threads whose text started as an AI draft, edited or not: the visitor is told
  let inbox = null, open = null, known = null, endpoint = null;

  const complain = message => {
    $("#support-alarm").hidden = !message;
    $("#support-alarm").textContent = message || "";
  };
  const standing = thread => states[thread.state === "waiting" && thread.stage === "team" ? "team" : thread.state];
  /** The name of a request: its subject or, when none was chosen, its first words. */
  const named = thread => thread.category === "other" ? thread.title : inbox.categories[thread.category];
  const dollars = value => new Intl.NumberFormat("fr-BE", {style: "currency", currency: "USD", currencyDisplay: "narrowSymbol"}).format(value);

  /* One action on the server, with its button held meanwhile. Returns the answer, or null when refused. */
  async function act(button, payload, done) {
    button.disabled = true;
    try {
      const answer = await call("support", payload);
      complain(null);
      if (done) toast(done);
      return answer;
    } catch (error) {
      complain("Action refusée\u00a0: " + error.message);
      return null;
    } finally {
      button.disabled = false;
      if (document.activeElement === document.body) button.focus();      // it lost the focus while it was held
    }
  }

  /* ---------- The queue ---------- */

  function showInbox(data) {
    $("#support").hidden = !data.threads;
    if (!data.threads) return;
    inbox = data;
    const {counts, categories, answers} = data;
    const mine = data.threads.filter(thread => thread.state === "waiting" && thread.stage === "person").length;
    globalThis.supportWaiting = mine;
    showTeam(data.team, data.now);
    showTelegram(data.telegram, data.now);
    if (data.telegram?.error) supportTroubles.push("Telegram est en panne");
    render();
    $("#support-counts").textContent = number(mine) + " pour vous, " + (data.team ? number(counts.waiting - mine) + " chez l’équipe, " : "")
      + plural(counts.answered, "répondue", "répondues") + ", " + plural(counts.closed, "fermée", "fermées")
      + (data.typical_h == null ? "" : ". Votre première réponse en " + duration(data.typical_h * 3600) + " d’habitude");
    const filter = $("#support-filter");
    if (filter.options.length === 1) filter.append(...Object.entries(categories).map(([value, text]) => el("option", {value, text})));
    $("#support-push").hidden = !data.push_key || !("serviceWorker" in navigator) || !("PushManager" in globalThis);
    $("#support-push").setAttribute("aria-checked", String(data.owners.includes(endpoint)));
    $("#thread-draft").hidden = !data.draft;

    const focused = document.activeElement?.dataset?.thread;
    // a security report that waits for the owner comes first, whatever its date; the others keep the server's order: the owner's, then the team's
    const urgent = thread => thread.state === "waiting" && thread.stage === "person" && (thread.category === "security" || thread.why === "security");
    const rows = data.threads.filter(thread => !filter.value || thread.category === filter.value).sort((a, b) => urgent(b) - urgent(a));
    $("#support-queue").replaceChildren(...(rows.length ? rows.map(thread => {
      const button = el("button", {type: "button", class: "open", "data-thread": thread.id, "aria-current": open?.id === thread.id && "true"},
        led(standing(thread)[1]),
        el("b", {text: named(thread)}),
        el("small", {text: thread.waiting ? "attend depuis " + duration(data.now - thread.waiting) : standing(thread)[0].toLowerCase() + " " + ago(thread.updated, data.now)}),
        data.team && thread.state === "waiting" ? el("small", {class: "whose", text: thread.stage === "team" ? "Chez l’équipe" : "Pour vous" + (reasons[thread.why] ? "\u00a0: " + reasons[thread.why] : "")}) : null,
        thread.preview === named(thread) ? null : el("span", {class: "preview", text: thread.preview}),
        el("small", {class: "about", text: languages[thread.lang] + ", " + plural(thread.messages, "message", "messages") + (thread.contact ? ", laisse un contact" : "")}));
      button.addEventListener("click", () => select(thread.id));
      return el("li", {"data-urgent": urgent(thread) && "true"}, button);
    }) : [el("li", {class: "empty", text: counts.waiting && filter.value ? "Aucune demande sur ce sujet." : "Aucune demande en attente."})]));
    if (focused) $(`#support-queue [data-thread="${focused}"]`)?.focus();

    $("#known summary").textContent = "Réponses connues (" + number(answers.length) + ")";
    if (!$("#known-list").contains(document.activeElement)) showKnown(answers);
  }

  /* ---------- The team ---------- */

  function showTeam(team, now) {
    $("#team").hidden = !team;
    globalThis.supportTroubles = [];
    if (!team) return;
    const {mail, phone, google, cases} = team, queue = (cases.new ?? 0) + (cases.waiting ?? 0);
    const queued = queue ? " " + plural(queue, "demande attend.", "demandes attendent.") : "";
    $("#team-switch").setAttribute("aria-checked", String(!team.paused));
    $("#team-state").textContent = ({pause: "En pause\u00a0: rien ne part.", budget: "Arrêtée\u00a0: le budget est atteint.", error: "Arrêtée\u00a0: la base de données ne répond pas."}[team.shut]
      ?? (team.busy.length ? "Au travail\u00a0: " + team.busy.map(agent => agents[agent]).join(", ") + "." : "En service, personne au travail.")) + queued;
    const facts = [], add = (name, level, detail, ...more) => facts.push(el("li", {"data-level": level}, led(level), el("b", {text: name}), el("small", {text: detail}), ...more));
    const near = team.usd_today >= .8 * team.daily_usd || team.usd_month >= .8 * team.monthly_usd;
    add("Dépense", team.shut === "budget" || near ? "warn" : "ok", dollars(team.usd_today) + " sur " + dollars(team.daily_usd) + " aujourd’hui, " + dollars(team.usd_month) + " sur "
      + dollars(team.monthly_usd) + " ce mois-ci, " + dollars(team.case_usd) + " au plus par passage. Modèle\u00a0: " + team.model);
    if (team.shut) supportTroubles.push({pause: "l’équipe IA est en pause", budget: "le budget de l’équipe IA est atteint"}[team.shut] ?? "l’équipe IA est arrêtée");
    if (mail) {
      const troubles = Object.entries(mail.trouble).map(([server, what]) => (server === "imap" ? "la réception " : "l’envoi ") + (what === "password" ? "refuse le mot de passe" : "ne répond pas"));
      const known = leftovers.flatMap(([, codes]) => codes), sum = codes => codes.reduce((n, code) => n + (mail.left[code] ?? 0), 0);
      const left = [...leftovers, ["illisibles ou inclassables", Object.keys(mail.left).filter(code => !known.includes(code))]].map(([label, codes]) => [sum(codes), label]).filter(([n]) => n);
      add("Boîte " + mail.address, troubles.length ? "down" : "ok", (troubles.length ? "Panne\u00a0: " + troubles.join(", ") + ". " : "") + (mail.checked ? "Relevée " + ago(mail.checked, now) : "Pas encore relevée")
        + (mail.waiting ? ", " + plural(mail.waiting, "lettre à envoyer", "lettres à envoyer") : "") + (mail.unread ? ", " + plural(mail.unread, "lettre attend l’équipe", "lettres attendent l’équipe") : "") + ". "
        + (left.length ? "Laissés pour vous, non lus\u00a0: " + left.map(([n, label]) => label + " (" + number(n) + ")").join(", ") + "." : "Aucun message laissé pour vous."));
      if (troubles.length) supportTroubles.push("la boîte mail du support est en panne");
      for (const [name, threads, detail] of [["Lettres non remises", mail.failed, "La personne n’a pas reçu la réponse."],
        ["Lettres à vérifier", mail.unsure, "Coupées pendant l’envoi\u00a0: personne ne sait si elles sont arrivées. Elles ne repartent pas seules."]]) {
        if (!threads.length) continue;
        supportTroubles.push(name.toLowerCase());
        add(name, "warn", detail, el("div", {class: "actions"}, ...threads.map(thread => {
          const button = el("button", {type: "button", class: "quiet", text: "Demande " + thread});
          button.addEventListener("click", () => select(thread));
          return button;
        })));
      }
    } else add("Boîte mail", "off", "Éteinte\u00a0: l’équipe ne répond qu’aux demandes du site." + (team.mail_off ? " Raison\u00a0: " + team.mail_off : ""));
    if (phone) add("Téléphone " + phone.number + "\u00a0: " + (phone.open ? "ouvert" : shuts[phone.shut] ?? "fermé"), phone.open ? "ok" : phone.shut === "busy" ? "busy" : "warn",
      number(phone.minutes) + " sur " + number(phone.monthly_minutes) + " minutes ce mois-ci, " + plural(phone.calls_today, "appel", "appels") + " en 24 heures, " + number(phone.max_minutes) + " minutes au plus par appel"
        + (phone.model ? ". Modèle\u00a0: " + phone.model : ""));
    if (phone && !phone.open && phone.shut !== "busy" && !team.shut) supportTroubles.push("le téléphone est fermé");
    if (google) {
      const parts = {notes: "les notes", calendar: "l’agenda", register: "le registre", appointments: "les rendez-vous à retirer"}, down = Object.entries(google.trouble);
      add("Google Workspace", down.length ? "down" : google.cut ? "warn" : google.at ? "ok" : "busy", (down.length ? "Panne\u00a0: " + down.map(([part, why]) => parts[part] + " ("
        + ({key: "accès refusé, relancez deploy/google/setup.py", network: "Google ne répond pas", busy: "trop de demandes, nouvel essai bientôt"}[why] ?? "refus de Google") + ")").join(", ") + ". " : "")
        + (google.at ? "Lu " + ago(google.at, now) : "Pas encore lu") + ". " + plural(google.docs, "document de notes", "documents de notes") + (google.cut ? ", trop longs\u00a0: les agents n’en lisent que le début" : "") + ". "
        + (!google.bookable ? "Aucun rendez-vous possible\u00a0: team.google.hours est vide." : google.appointments.length ? "Rendez-vous\u00a0:" : "Aucun rendez-vous prévu."),
        el("div", {class: "actions"}, ...google.appointments.map(({thread, start}) => {
          const button = el("button", {type: "button", class: "quiet", text: full(start) + ", demande " + thread});
          button.addEventListener("click", () => select(thread));
          return button;
        })));
      if (down.length) supportTroubles.push("Google Workspace est en panne");
    }
    if (team.errors.length) add("Erreurs depuis le démarrage", "warn", team.errors.map(error => error.what + ", " + number(error.n) + " fois, la dernière " + ago(error.at, now)).join(". "));
    $("#team-summary").textContent = supportTroubles.length ? "À voir\u00a0: " + supportTroubles.join(", ")
      : dollars(team.usd_month) + " sur " + dollars(team.monthly_usd) + " ce mois-ci, " + (mail ? "boîte mail relevée " + (mail.checked ? ago(mail.checked, now) : "bientôt") : "boîte mail éteinte");
    if (!$("#team-facts").contains(document.activeElement)) $("#team-facts").replaceChildren(...facts);
  }
  $("#team-switch").addEventListener("click", async event => {
    const pause = event.currentTarget.getAttribute("aria-checked") === "true";
    const data = await act(event.currentTarget, {action: pause ? "pause" : "resume"}, pause ? "Équipe en pause" : "Équipe au travail");
    if (data) showInbox(data);
  });

  /* ---------- The owner's Telegram ---------- */

  const faults = {key: "Telegram refuse la clé du bot. Prenez l’actuelle chez @BotFather, supprimez telegram.key sur le serveur, écrivez-la dans un nouveau, puis recréez le conteneur.",
    elsewhere: "Une autre machine lit ce bot, et une seule peut le faire. Supprimez telegram.key sur l’autre. Si vous n’en avez pas d’autre et que cette ligne reste plus d’une minute, quelqu’un a la clé\u00a0: changez-la chez @BotFather (/revoke).",
    network: "Telegram ne répond plus. Le serveur réessaie tout seul.",
    blocked: "Vous avez bloqué le bot dans Telegram. Débloquez-le dans sa conversation.",
    error: "Une erreur chez nous arrête le bot. Le serveur réessaie tout seul, et le journal dit laquelle («\u00a0Support Telegram\u00a0»)."};
  let invitation = null, asking = false;       // the link just made, which the server does not keep; whether "Délier" waits for a yes

  function showTelegram(telegram, now) {
    const block = $("#telegram"), focused = document.activeElement;
    block.hidden = !telegram;
    if (!telegram) return;
    const {bot, linked, away, at, error, code_until: until} = telegram, name = bot ? "@" + bot : "", left = end => time(end) + " (encore " + duration(end - now) + ")";
    if (linked && invitation) toast("Telegram relié");
    if (linked || invitation?.expires <= now) invitation = null;
    asking &&= linked;
    block.dataset.level = error ? "down" : linked ? "ok" : "off";
    const heard = at ? "Telegram a répondu " + ago(at, now) + ". " : error ? "" : "Telegram n’a pas encore répondu.";       // a refusal is an answer
    $("#telegram-state").textContent = asking ? "Délier votre compte\u00a0? Le bot vide ses messages et ne vous écrira plus. Ce qu’il vous a dit hors d’une demande il y a plus de 48 heures reste dans Telegram\u00a0: supprimez la conversation. Les demandes restent ici."
      : error ? (faults[error] ?? "Le bot est en panne (" + error + ").") + " " + heard + "En attendant, tout est ici."
      : linked ? "Relié" + (name && " au bot " + name) + ", " + (away ? "sans son (/absent)" : "avec le son") + ". " + heard.trim()
      : invitation ? "Ouvrez ce lien sur un appareil où vous avez Telegram, puis touchez «\u00a0Démarrer\u00a0». Il sert une fois, jusqu’à " + left(invitation.expires) + "."
      : until > now ? "Un lien attend d’être ouvert, jusqu’à " + left(until) + ". S’il est perdu, faites-en un autre."
      : bot ? name + " peut vous écrire quand une demande est pour vous, et vous y répondez de là." : "Le serveur n’a pas encore joint Telegram.";
    if (invitation) Object.assign($("#telegram-open"), {href: invitation.link, textContent: "Ouvrir " + (name || "le bot") + " dans Telegram"});
    const shown = [[$("#telegram-no"), asking], [$("#telegram-yes"), asking], [$("#telegram-open"), invitation && !error],
      [$("#telegram-link"), bot && !linked && !invitation && !error], [$("#telegram-unlink"), linked && !asking]];
    for (const [one, on] of shown) one.hidden = !on;
    if (block.contains(focused) && focused.hidden) (shown.find(([, on]) => on)?.[0] ?? $("#telegram-state")).focus();      // what had the focus is gone
  }
  const ask = yes => { asking = yes; showTelegram(inbox.telegram, inbox.now); };
  $("#telegram-link").addEventListener("click", async event => {
    invitation = await act(event.currentTarget, {action: "telegram_link"});
    showTelegram(inbox.telegram, inbox.now);
    if (invitation) $("#telegram-open").focus();
  });
  $("#telegram-unlink").addEventListener("click", () => ask(true));
  $("#telegram-no").addEventListener("click", () => ask(false));
  $("#telegram-yes").addEventListener("click", async event => {
    const data = await act(event.currentTarget, {action: "telegram_unlink"}, "Telegram délié");
    if (!data) return;
    asking = false;
    showInbox(data);
  });

  /** Said in a call without a code: no page shows its answer. */
  const unseen = steps => steps.some(step => step.action === "arrive" && step.by === "phone");
  // What a step says; `who` is its agent, or "Vous".
  const channel = step => step.by === "mail" ? "par e-mail" : step.by === "phone" ? "par téléphone" : "sur le site";
  const tales = {
    arrive: (who, step) => "La demande arrive " + channel(step),
    collect: who => who + " la relève",
    read: who => who + " lit",
    pass: (who, step) => step.agent === "owner" ? "Vous la rendez à l’équipe" : who + (step.to === "owner" ? " vous la confie" : " la passe à " + (agents[step.to] ?? step.to)),
    search: who => who + " cherche dans la documentation",
    web: who => who + " cherche sur internet",
    ask: (who, step) => who + " demande à Merle " + (asked[step.what] ?? "les données du réseau"),
    write: who => who + " écrit",
    check: who => who + " relit",
    send: who => who === "Vous" ? "Vous répondez" : who + " envoie la réponse",
    sent: (who, step, steps) => step.by === "mail" ? "La réponse est partie par e-mail" : unseen(steps) ? "La réponse s’écoute en rappelant" : "La réponse est sur le site",
    wait: (who, step) => "En attente\u00a0: " + (delays[step.why] ?? step.why),
    hold: (who, step) => who === "Vous" ? "Vous la reprenez" : "Pour vous\u00a0: " + (reasons[step.why] ?? step.why),
    close: () => "Demande fermée",
    ring: who => "Le téléphone de " + who + " sonne",
    talk: (who, step, steps) => who + ((steps.slice(0, steps.indexOf(step)).findLast(one => one.action === "talk") ?? step).agent === step.agent ? " est en ligne" : " prend l’appel"),
    hangup: who => who + " raccroche",
  };

  /* ---------- One request ---------- */

  const message = (from, at, text, ai, agent) => el("li", {"data-from": from},
    el("small", {text: (agent ? (agents[agent] ?? agent) + ", IA" : authors[from]) + (ai ? ", à partir d’un brouillon par IA" : "") + (at ? ", " + full(at) : "")}), el("p", {text}));

  const byMail = thread => thread.steps.some(step => step.action === "arrive" && step.by === "mail");
  const byPhone = thread => unseen(thread.steps) || thread.steps.some(step => step.action === "ring");
  /** Whether a reply is only on the page of the request until the mailbox is on again. */
  const held = thread => byMail(thread) && !inbox.team?.mail;

  // The text area is never touched here, and messages are only appended: a reply being written survives the polls.
  function showThread(thread) {
    const same = open?.id === thread.id;
    if (!same && open) written.set(open.id, box.value);
    open = thread;
    $("#support-thread").hidden = false;
    $("#support").dataset.open = "";      // a phone shows the request in place of the list
    const [label, level] = standing(thread), {steps} = thread, theirs = Boolean(inbox.team) && thread.stage === "team", left = steps.findLast(step => step.action === "hold");
    $("#thread-title").replaceChildren(named(thread) + " ", el("span", {class: "state"}, led(level), label));
    const {view, relay, relay_name: name, area} = thread.context;
    const facts = [["Reçue", full(thread.created) + (byMail(thread) ? ", par e-mail" : byPhone(thread) ? ", par téléphone" : "")],
      inbox.team && thread.state === "waiting" && ["Chez", theirs ? "L’équipe" : "Vous" + (left && left.agent !== "owner" ? "\u00a0: " + (reasons[left.why] ?? left.why) : "")],
      ["Langue", languages[thread.lang]], ["Contact", thread.contact || (unseen(steps) ? "Aucun\u00a0: la réponse s’écoute en rappelant, avec le numéro de dossier" : "Aucun")],
      held(thread) && ["Boîte mail", "Éteinte\u00a0: une réponse écrite ici ne part par e-mail qu’à son retour. Pour répondre tout de suite, écrivez à ce contact depuis votre messagerie."],
      ["À l’écran", [view && "vue " + view, relay && "répéteur " + (name ? name + " (" + relay + ")" : relay), area && "zone " + area].filter(Boolean).join(", ") || "Non transmis"],
      thread.closed && ["Fermée", full(thread.closed) + ", " + (closers[thread.closed_by] ?? "")],
      thread.blocked && ["Réseau", "Bloqué\u00a0: il ne peut plus écrire"]].filter(Boolean);
    $("#thread-facts").replaceChildren(...facts.flatMap(([term, text]) => [el("dt", {text: term}), el("dd", {text})]));
    $("#thread-steps").hidden = !steps.length;
    $("#thread-steps summary").textContent = "Parcours dans l’équipe (" + plural(steps.length, "étape", "étapes") + ")";
    $("#thread-steps .log").replaceChildren(...byDay(steps, step => [(tales[step.action] ?? (() => step.action))(agents[step.agent] ?? "Vous", step, steps), step.say && el("span", {class: "target", text: "«\u00a0" + step.say + "\u00a0»"})].filter(Boolean)));
    $("#thread-theirs").hidden = !theirs;
    $("#thread-give").hidden = !inbox.team || thread.state === "closed" || thread.stage !== "person";
    $("#thread-take").hidden = !inbox.team || thread.state === "closed" || thread.stage === "person";
    $("#thread-close").hidden = thread.state === "closed";
    $("#thread-block").textContent = thread.blocked ? "Débloquer le réseau" : "Bloquer 30 jours";
    const list = $("#thread-messages");
    if (!same) {
      list.replaceChildren();
      box.value = written.get(thread.id) ?? "";
      $("#thread-ai").hidden = !drafted.has(thread.id);
      $("#thread-talk").hidden = !thread.transcript.length;
      $("#thread-talk").open = $("#thread-steps").open = false;
      $("#thread-talk .talk").replaceChildren(...thread.transcript.map(turn => message(turn.role, null, turn.text)));
    }
    const last = Number(list.lastElementChild?.dataset.id ?? 0);
    for (const one of thread.messages.filter(one => one.id > last)) {
      const item = message(one.from, one.at, one.text, one.ai, one.agent);
      item.dataset.id = one.id;
      list.append(item);
    }
  }

  function hideThread() {
    if (open) written.set(open.id, box.value);
    open = null;
    $("#support-thread").hidden = true;
    delete $("#support").dataset.open;
  }

  async function select(id) {
    try {
      showThread(await call("support/" + id));
      complain(null);
      $("#thread-title").focus();
      await poll();
    } catch (error) {
      complain("Demande illisible\u00a0: " + error.message);
    }
  }

  async function done(answer) {
    if (answer?.id === open?.id && answer?.messages) showThread(answer);
    if (answer) await poll();
    if (document.activeElement === document.body) $("#thread-title").focus({preventScroll: true});      // the button used is gone
  }

  $("#thread-form").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter, id = open.id, text = box.value;
    const answer = await act(button, {action: button.value, id, text, draft: drafted.has(id)}, button.value === "note" ? "Note gardée" : held(open) ? "Réponse gardée, l’e-mail attend la boîte" : "Réponse envoyée");
    if (!answer) return;
    written.delete(id);
    if (open?.id === id && box.value === text) { box.value = ""; $("#thread-ai").hidden = true; }
    if (open?.id !== id || !box.value) drafted.delete(id);
    await done(answer);
  });
  // only an emptied box starts a text of one's own
  box.addEventListener("input", () => {
    if (box.value.trim()) return;
    drafted.delete(open.id);
    $("#thread-ai").hidden = true;
  });
  $("#thread-draft").addEventListener("click", async event => {
    const button = event.currentTarget, id = open.id;
    if (box.value.trim() && !window.confirm("Remplacer le texte en cours par un brouillon ?")) return;
    const before = box.value;
    button.textContent = "Merle rédige…";
    const answer = await act(button, {action: "draft", id});
    button.textContent = "Brouillon par IA";
    if (!answer) return;
    if (open?.id !== id) { written.set(id, answer.draft); drafted.add(id); return; }
    if (box.value !== before && !window.confirm("Vous avez écrit entre-temps. Remplacer votre texte par le brouillon ?")) return;
    box.value = answer.draft;
    drafted.add(id);
    $("#thread-ai").hidden = false;
    box.focus();
  });
  $("#thread-give").addEventListener("click", async event => done(await act(event.currentTarget, {action: "give", id: open.id}, "Demande rendue à l’équipe")));
  $("#thread-take").addEventListener("click", async event => done(await act(event.currentTarget, {action: "take", id: open.id}, "La demande est à vous")));
  $("#thread-close").addEventListener("click", async event => done(await act(event.currentTarget, {action: "close", id: open.id}, "Demande fermée")));
  $("#thread-block").addEventListener("click", async event => {
    const {id, blocked} = open;
    if (!blocked && !window.confirm("Ce réseau ne pourra plus écrire pendant 30 jours, et la demande sera fermée. D’autres personnes peuvent partager ce réseau. Continuer ?")) return;
    await done(await act(event.currentTarget, {action: blocked ? "unblock" : "block", id}, blocked ? "Réseau débloqué" : "Réseau bloqué"));
  });
  $("#thread-delete").addEventListener("click", async event => {
    const {id} = open;
    if (!window.confirm("Supprimer cette demande et ses messages ? La suppression est définitive.")) return;
    const answer = await act(event.currentTarget, {action: "delete", id}, "Demande supprimée");
    if (!answer) return;
    hideThread();
    written.delete(id);
    showInbox(answer);
  });
  $("#thread-hide").addEventListener("click", () => {
    const {id} = open;
    hideThread();
    showInbox(inbox);
    $(`#support-queue [data-thread="${id}"]`)?.focus();
  });

  /* ---------- Known answers ---------- */

  function edit(answer) {
    known = answer?.id ?? null;
    $("#known-lang").value = answer?.lang ?? "fr";
    $("#known-question").value = answer?.question ?? "";
    $("#known-text").value = answer?.answer ?? "";
    $("#known-save").textContent = known ? "Remplacer" : "Ajouter";
  }
  edit(null);

  function showKnown(answers) {
    $("#known-list").replaceChildren(...answers.map(answer => {
      const change = el("button", {type: "button", class: "open"}, el("small", {text: answer.lang}), el("b", {text: answer.question}),
        el("small", {text: ago(answer.updated)}), el("span", {class: "preview", text: answer.answer}));
      change.addEventListener("click", () => { edit(answer); $("#known-question").focus(); });
      const forget = el("button", {type: "button", class: "danger", text: "Supprimer", "aria-label": "Supprimer « " + answer.question + " »"});
      forget.addEventListener("click", async () => {
        if (!window.confirm("Supprimer cette réponse connue ?")) return;
        const data = await act(forget, {action: "forget", answer: answer.id}, "Réponse supprimée");
        if (!data) return;
        if (known === answer.id) edit(null);
        showInbox(data);
        showKnown(data.answers);
      });
      return el("li", {}, change, forget);
    }));
  }

  $("#thread-learn").addEventListener("click", () => {
    if (($("#known-question").value || $("#known-text").value) && !window.confirm("Remplacer la réponse connue en cours d’écriture ?")) return;
    const reply = open.messages.findLast(one => one.from === "human" || one.from === "agent");
    edit({lang: open.lang, answer: (reply?.text ?? "").slice(0, 1500)});
    $("#known").open = true;
    $("#known-question").focus();
  });
  $("#known-form").addEventListener("reset", event => { event.preventDefault(); edit(null); });
  $("#known-form").addEventListener("submit", async event => {
    event.preventDefault();
    const payload = {action: "learn", lang: $("#known-lang").value, question: $("#known-question").value, text: $("#known-text").value};
    const data = await act($("#known-save"), known ? {...payload, answer: known} : payload, "Réponse connue enregistrée");
    if (!data) return;
    edit(null);
    showInbox(data);
    showKnown(data.answers);
  });

  /* ---------- Notifications ---------- */

  $("#support-push").addEventListener("click", async event => {
    const button = event.currentTarget;
    try {
      const on = button.getAttribute("aria-checked") !== "true";
      const registration = await navigator.serviceWorker.register("/sw.js");
      let subscription = await registration.pushManager.getSubscription();
      if (on) {
        if (await Notification.requestPermission() !== "granted") throw new Error("notifications refusées par le navigateur");
        await navigator.serviceWorker.ready;
        if (!subscription) {
          subscription = await registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: inbox.push_key});
          // The dashboard shares this subscription (frontend/src/lib/logic/pwa.js): it must not take it for mesh alerts.
          const settings = "mi-alerts:/";
          localStorage.setItem(settings, JSON.stringify({...JSON.parse(localStorage.getItem(settings) || "{}"), support: true}));
        }
      }
      const data = subscription && await act(button, {action: on ? "subscribe" : "unsubscribe", subscription: subscription.toJSON()},
        on ? "Notifications activées" : "Notifications coupées");
      endpoint = subscription?.endpoint ?? null;
      if (data) showInbox(data);
    } catch (error) {
      complain("Notifications indisponibles\u00a0: " + error.message);
    }
  });

  /* ---------- Loop ---------- */

  async function poll() {
    const data = await call("support");
    showInbox(data);
    const listed = open && data.threads?.find(thread => thread.id === open.id);
    if (listed && (listed.updated !== open.updated || listed.stage !== open.stage || listed.stage === "team")) {      // the team moves on without a new date
      const thread = await call("support/" + listed.id);
      if (open?.id === thread.id) showThread(thread);
    }
  }
  $("#support-filter").addEventListener("change", () => showInbox(inbox));

  (async () => {
    const registration = await navigator.serviceWorker?.getRegistration("/").catch(() => null);
    endpoint = (await registration?.pushManager?.getSubscription().catch(() => null))?.endpoint ?? null;
    for (;;) {
      await poll().then(() => { if ($("#support-alarm").textContent.startsWith("Actualisation")) complain(null); },
        error => complain("Actualisation impossible\u00a0: " + error.message));
      if (location.hash === "#support" && !globalThis.supportShown) { globalThis.supportShown = true; $("#support").scrollIntoView(); }
      await new Promise(resolve => setTimeout(resolve, POLL_MS));
    }
  })();
}
