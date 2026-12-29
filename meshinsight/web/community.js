// Volunteer computers and the two leaderboards: the page names its board, the messages follow its language (French here).
const main = document.querySelector("#content"), board = main.dataset.board;
const messages = JSON.parse(document.querySelector("#messages").textContent);
const LANG = document.documentElement.lang, LOCALE = LANG === "en" ? "en-GB" : LANG + "-BE";
const T = text => messages[text] ?? text;
const api = "/api/community/v1/";
const states = {
  online: "En ligne", occupied: "Occupé", offline: "Hors ligne", queued: "En attente",
  running: "En cours", validated: "Validées", failed: "Échouées", quarantined: "En quarantaine",
  submitted: "À vérifier", local: "Calculées par le site",
};
const categories = {"coverage-histogram-v1": "Contrôle de la couverture", "coverage-tile-v1": "Carte de couverture nationale",
  "learned-fit-v1": "Entraînement du modèle radio", "plan-sites-v1": "Recherche d’emplacements", "analysis-stage-v1": "Étapes de l’analyse nationale",
  "repeater-photos-v1": "Photos des scans 3D (machines du site)", "repeater-mesh-v1": "Modèles 3D des répéteurs"};
const order = ["validated", "local", "submitted", "running", "queued", "quarantined", "failed"];
const rules = {
  compute: "Chaque machine figure au classement, sous son alias aléatoire ou le pseudo choisi. Les points suivent le travail, comme sur Folding@home : une tuile de la carte de couverture validée rapporte un point par centaine de cellules calculées, une tuile de contrôle un point. Une tuile n’est validée qu’après le recalcul secret d’une partie de ses cellules par le site ; une reprise ou un envoi répété ne rapporte rien de plus.",
  wardrive: "Chaque wardriver figure au classement, sous un alias qui ne révèle ni sa radio ni sa clé : avec une clé partagée, il est identifié par la radio qui envoie les relevés ; avec une clé individuelle, par sa clé. Une découverte directe valide compte avec ou sans réponse. Chaque maille belge d’environ 1 km vaut, une fois par période, 3 points si elle n’a pas été documentée dans les 90 jours précédents, 2 si elle l’a été un seul jour, puis 1. Un score apparaît à partir de trois mailles. Les relevés d’origine restent privés.",
};
const update = document.querySelector("#update");
const period = document.querySelector("#period");

function say(text, kind) {
  if (kind) update.dataset.kind = kind; else delete update.dataset.kind;
  update.textContent = text;
}

async function request(path, options = {}) {
  const response = await fetch(api + path, {cache: "no-store", ...options}).catch(() => {
    throw new Error("Pas de connexion au site.");
  });
  const data = await response.json().catch(() => { throw new Error("Le site ne répond pas. Réessayez dans un instant."); });     // a proxy's own page
  if (!response.ok) throw new Error(LANG === "fr" || data.error in messages ? data.error : "La demande a été refusée.");
  return data;
}

function table(headers, rows, empty) {
  if (!rows.length) {
    const message = document.createElement("p");
    message.textContent = T(empty);
    return message;
  }
  const element = document.createElement("table");
  element.className = "pg-table";
  const heading = element.createTHead().insertRow();
  for (const header of headers) {
    const column = document.createElement("th");
    column.scope = "col";
    if (header === "Points" || header === "Tâches") column.className = "is-number";
    column.textContent = T(header);
    heading.append(column);
  }
  const body = element.createTBody();
  let group;
  for (const row of rows) {
    const line = body.insertRow();
    row.forEach((value, i) => {
      if (headers[i] === "Catégorie") {       // said once for all its rows
        if (group?.textContent === value) { group.rowSpan++; return; }
        group = line.insertCell();
        group.textContent = value;
        return;
      }
      const cell = line.insertCell(), number = typeof value === "number";
      cell.textContent = number ? value.toLocaleString(LOCALE) : value;
      if (number) cell.className = headers[i] === "#" ? "is-rank" : "is-number";
    });
  }
  return element;
}

async function refreshWorkers() {
  const data = await request("workers");
  const counts = {online: 0, occupied: 0, offline: 0};
  for (const worker of data.workers) counts[worker.state]++;
  document.querySelector("#worker-counts").replaceChildren(...Object.entries(counts).map(([state, count]) => {
    const panel = document.createElement("div");
    const label = document.createElement("dt");
    const amount = document.createElement("dd");
    label.textContent = T(states[state]);
    amount.textContent = count;
    panel.append(label, amount);
    return panel;
  }));
  document.querySelector("#worker-list").replaceChildren(table(["Pseudo", "État"],
    data.workers.map(w => [w.alias, T(states[w.state])]), "Aucune machine pour l’instant."));
  document.querySelector("#tasks").replaceChildren(table(["Catégorie", "État", "Tâches"],
    data.tasks.map(job => ({...job, name: T(categories[job.category] ?? job.category)}))
      .sort((a, b) => a.name.localeCompare(b.name) || order.indexOf(a.status) - order.indexOf(b.status))
      .map(job => [job.name, T(states[job.status]), job.count]), "Aucune tâche à afficher."));
  document.querySelector("#workers").hidden = false;      // once there is something to say
  say(T("États arrêtés à {time}.").replace("{time}", new Date(data.updated_at * 1000).toLocaleTimeString(LOCALE, {
    hour: "2-digit", minute: "2-digit",
  })));
}

async function refreshScores() {
  const selected = period.value;
  const data = await request(board + "/" + selected);
  if (selected !== period.value) return;
  const scores = document.querySelector("#scores");
  const rows = data.scores;
  if (board === "compute") {
    scores.replaceChildren(...["cpu", "gpu"].flatMap(resource => {
      const title = document.createElement("h2");
      title.textContent = resource.toUpperCase();
      return [title, table(["#", "Pseudo", "Points"], rows.filter(row => row.resource === resource)
        .map((row, i) => [i + 1, row.nickname, row.points]), "Aucun score pour cette période.")];
    }));
  } else {
    scores.replaceChildren(table(["#", "Pseudo", "Points"], rows.map((row, i) => [i + 1, row.nickname, row.points]),
      "Aucun score pour cette période."));
  }
  const start = new Date(data.starts * 1000).toLocaleDateString(LOCALE, {timeZone: "UTC", day: "numeric", month: "long"});
  const end = new Date(data.ends * 1000 - 1).toLocaleDateString(LOCALE, {timeZone: "UTC", day: "numeric", month: "long"});
  say(T("Du {start} au {end} (UTC).").replace("{start}", start).replace("{end}", end));
}

function refresh() {
  return (board === "workers" ? refreshWorkers() : refreshScores())
    .catch(error => { say(T(error.message), "error"); });
}

async function init() {
  if (board !== "workers") {
    document.querySelector("#ranking").hidden = false;
    document.querySelector("#rule").textContent = T(rules[board]);
    document.querySelector("#credential-name").textContent = T(board === "compute" ? "Jeton de la machine" : "Clé individuelle BeMeshLink");
    document.querySelector("#credentials-help").textContent = T(board === "compute"
      ? "Le jeton de votre machine suffit pour remplacer son alias par un pseudo, ou pour la sortir du classement et de la page des calculateurs, sans arrêter de calculer. Pour y revenir, choisissez un pseudo."
      : "Votre clé individuelle suffit pour remplacer votre alias par un pseudo, ou pour sortir du classement. Pour y revenir, choisissez un pseudo. Vos relevés restent enregistrés : la vue Mesurer permet de les télécharger ou de les effacer. Avec une clé partagée, écrivez-nous en donnant votre alias : l’adresse est sur la page Vie privée.");
    period.addEventListener("change", refresh);
  }
  await refresh();
  setInterval(refresh, board === "workers" ? 15000 : 60000);
}

const profile = document.querySelector("#profile");
profile.addEventListener("submit", async event => {
  event.preventDefault();
  const withdraw = event.submitter?.value === "withdraw";
  const credential = document.querySelector("#credential");
  const token = credential.value.trim();
  const nickname = document.querySelector("#nickname").value.trim();
  const feedback = document.querySelector("#profile-feedback");
  const answer = (text, kind) => { feedback.dataset.kind = kind; feedback.textContent = T(text); };
  if (!token || (!withdraw && !nickname)) {
    answer("Saisissez votre jeton ou votre clé, et un pseudo.", "error");
    return;
  }
  credential.value = "";
  try {
    await request(board + "/profile", {
      method: "POST",
      headers: {"Content-Type": "application/json", "Authorization": "Bearer " + token},
      body: JSON.stringify({nickname, withdraw}),
    });
    answer(withdraw ? "C’est fait : vous n’apparaissez plus au classement." : "Votre pseudo est enregistré.", "done");
    await refresh();
  } catch (error) {
    answer(error.message, "error");
  }
});
init().catch(error => { say(T(error.message), "error"); });
