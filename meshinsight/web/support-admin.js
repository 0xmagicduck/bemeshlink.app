// The inbox of /admin: requests of the visitors (support.py). Uses the helpers of compute-admin.js, loaded before it.
// Everything a visitor wrote goes through textContent; nothing here ever builds HTML from text.
{
  const POLL_MS = 15000;      // a slower clock than the workers': /admin allows 90 requests a minute
  const languages = {fr: "Français", nl: "Néerlandais", en: "Anglais"};
  const authors = {visitor: "Visiteur", human: "Vous", note: "Note interne"};
  const closers = {visitor: "par le visiteur", human: "par vous", time: "après un long silence"};
  const states = {waiting: ["Attend une réponse", "warn"], answered: ["Répondue", "ok"], closed: ["Fermée", "off"]};
  const box = $("#thread-text");
  const written = new Map();  // thread id → text not sent yet
  const drafted = new Set();  // threads whose text started as an AI draft, edited or not: the visitor is told
  let inbox = null, open = null, known = null, endpoint = null;

  const complain = message => {
    $("#support-alarm").hidden = !message;
    $("#support-alarm").textContent = message || "";
  };
  const state = name => el("span", {class: "state"}, led(states[name][1]), states[name][0]);

  /* One action on the server, with its button held meanwhile. Returns the answer, or null when refused. */
  async function act(button, payload, done) {
    button.disabled = true;
    try {
      const answer = await call("support", payload);
      complain(null);
      if (done) toast(done);
      return answer;
    } catch (error) {
      complain("Action refusée : " + error.message);
      return null;
    } finally {
      button.disabled = false;
    }
  }

  /* ---------- The queue ---------- */

  function showInbox(data) {
    $("#support").hidden = !data.threads;
    if (!data.threads) return;
    inbox = data;
    const {counts, categories, answers} = data;
    globalThis.supportWaiting = counts.waiting;
    render();
    $("#support-counts").textContent = plural(counts.waiting, "en attente", "en attente") + ", " + plural(counts.answered, "répondue", "répondues")
      + ", " + plural(counts.closed, "fermée", "fermées") + (data.typical_h == null ? "" : ". Première réponse en " + duration(data.typical_h * 3600) + " d’habitude");
    const filter = $("#support-filter");
    if (filter.options.length === 1) filter.append(...Object.entries(categories).map(([value, text]) => el("option", {value, text})));
    $("#support-push").hidden = !data.push_key || !("serviceWorker" in navigator) || !("PushManager" in globalThis);
    $("#support-push").setAttribute("aria-checked", String(data.owners.includes(endpoint)));
    $("#thread-draft").hidden = !data.draft;

    const focused = document.activeElement?.dataset?.thread;
    // a security report waits above the rest, whatever its date; the others keep the server's order
    const urgent = thread => thread.category === "security" && thread.state !== "closed";
    const rows = data.threads.filter(thread => !filter.value || thread.category === filter.value).sort((a, b) => urgent(b) - urgent(a));
    $("#support-queue").replaceChildren(...(rows.length ? rows.map(thread => {
      const button = el("button", {type: "button", class: "open", "data-thread": thread.id, "aria-current": open?.id === thread.id && "true"},
        led(states[thread.state][1]),
        el("b", {text: categories[thread.category]}),
        el("small", {text: thread.waiting ? "attend depuis " + duration(data.now - thread.waiting) : states[thread.state][0].toLowerCase() + " " + ago(thread.updated, data.now)}),
        el("span", {class: "preview", text: thread.preview ?? ""}),
        el("small", {class: "about", text: languages[thread.lang] + ", " + plural(thread.messages, "message", "messages") + (thread.contact ? ", laisse un contact" : "")}));
      button.addEventListener("click", () => select(thread.id));
      return el("li", {"data-urgent": urgent(thread) && "true"}, button);
    }) : [el("li", {class: "empty", text: counts.waiting && filter.value ? "Aucune demande sur ce sujet." : "Aucune demande en attente."})]));
    if (focused) $(`#support-queue [data-thread="${focused}"]`)?.focus();

    $("#known summary").textContent = "Réponses connues (" + number(answers.length) + ")";
    if (!$("#known-list").contains(document.activeElement)) showKnown(answers);
  }

  /* ---------- One request ---------- */

  const message = (from, at, text, ai) => el("li", {"data-from": from},
    el("small", {text: (authors[from] ?? (from === "user" ? "Visiteur" : "Merle")) + (ai ? ", à partir d’un brouillon par IA" : "") + (at ? ", " + full(at) : "")}), el("p", {text}));

  // The text area is never touched here, and messages are only appended: a reply being written survives the polls.
  function showThread(thread) {
    const same = open?.id === thread.id;
    if (!same && open) written.set(open.id, box.value);
    open = thread;
    $("#support-thread").hidden = false;
    $("#support").dataset.open = "";      // a phone shows the request in place of the list
    $("#thread-title").replaceChildren(inbox.categories[thread.category] + " ", state(thread.state));
    const {view, relay, relay_name: name, area} = thread.context;
    const facts = [["Reçue", full(thread.created)], ["Langue", languages[thread.lang]], ["Contact", thread.contact || "Aucun"],
      ["À l’écran", [view && "vue " + view, relay && "répéteur " + (name ? name + " (" + relay + ")" : relay), area && "zone " + area].filter(Boolean).join(", ") || "Non transmis"],
      thread.closed && ["Fermée", full(thread.closed) + ", " + (closers[thread.closed_by] ?? "")],
      thread.blocked && ["Réseau", "Bloqué : il ne peut plus écrire"]].filter(Boolean);
    $("#thread-facts").replaceChildren(...facts.flatMap(([term, text]) => [el("dt", {text: term}), el("dd", {text})]));
    $("#thread-close").hidden = thread.state === "closed";
    $("#thread-block").textContent = thread.blocked ? "Débloquer le réseau" : "Bloquer 30 jours";
    const list = $("#thread-messages");
    if (!same) {
      list.replaceChildren();
      box.value = written.get(thread.id) ?? "";
      $("#thread-ai").hidden = !drafted.has(thread.id);
      $("#thread-talk").hidden = !thread.transcript.length;
      $("#thread-talk").open = false;
      $("#thread-talk .talk").replaceChildren(...thread.transcript.map(turn => message(turn.role, null, turn.text)));
    }
    const last = Number(list.lastElementChild?.dataset.id ?? 0);
    for (const one of thread.messages.filter(one => one.id > last)) {
      const item = message(one.from, one.at, one.text, one.ai);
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
      complain("Demande illisible : " + error.message);
    }
  }

  async function done(answer) {
    if (answer?.id === open?.id && answer?.messages) showThread(answer);
    if (answer) await poll();
  }

  $("#thread-form").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter, id = open.id, text = box.value;
    const answer = await act(button, {action: button.value, id, text, draft: drafted.has(id)}, button.value === "note" ? "Note gardée" : "Réponse envoyée");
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
    const reply = open.messages.findLast(one => one.from === "human");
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
      complain("Notifications indisponibles : " + error.message);
    }
  });

  /* ---------- Loop ---------- */

  async function poll() {
    const data = await call("support");
    showInbox(data);
    const listed = open && data.threads?.find(thread => thread.id === open.id);
    if (listed && listed.updated !== open.updated) {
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
        error => complain("Actualisation impossible : " + error.message));
      if (location.hash === "#support" && !globalThis.supportShown) { globalThis.supportShown = true; $("#support").scrollIntoView(); }
      await new Promise(resolve => setTimeout(resolve, POLL_MS));
    }
  })();
}
