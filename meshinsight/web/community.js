const pages = {
  "/workers": ["workers", "Calculateurs bénévoles"],
  "/classement-calcul": ["compute", "Classement calcul"],
  "/classement-wardriving": ["wardrive", "Classement wardriving"],
};
const here = location.pathname.replace(/\/$/, "");
const [board, title] = pages[here];
const api = "/api/community/v1/";
const states = {
  online: "En ligne", occupied: "Occupé", offline: "Hors ligne", queued: "En attente",
  running: "En cours", validated: "Validées", failed: "Échouées", quarantined: "En quarantaine",
  submitted: "À vérifier", local: "Calculées par le site",
};
const rules = {
  compute: "Chaque worker figure au classement, sous son alias aléatoire ou le pseudo choisi. Vous pouvez en sortir à tout moment avec le jeton du worker, sans arrêter de calculer. Comme sur Folding@home, les points suivent le travail : une tuile de la carte de couverture validée rapporte un point par centaine de cellules calculées, une tuile de contrôle un point. Une tuile n’est validée qu’après le recalcul secret d’une partie de ses cellules par le site ; une reprise ou un envoi répété ne rapporte rien de plus. L’affichage distingue les tâches CPU et GPU.",
  wardrive: "Chaque wardriver figure au classement. Avec une clé individuelle, vous pouvez en sortir à tout moment ; avec une clé partagée, écrivez-nous (adresse sur la page Vie privée) en donnant votre alias. Avec une clé partagée, il est identifié par la radio qui envoie les relevés ; avec une clé individuelle, par sa clé. L’alias pseudonyme ne révèle ni la radio ni la clé. Une découverte directe valide envoyée à BeMeshLink compte avec ou sans réponse. Chaque maille belge d’environ 1 km vaut, une fois par période, 3 points si elle n’a pas été documentée dans les 90 jours précédents, 2 si elle l’a été un seul jour, puis 1. Un score apparaît à partir de trois mailles. Le pseudo est une pseudonymisation des contributions. Les relevés d’origine restent privés.",
};
const status = document.querySelector("#update");
const period = document.querySelector("#period");
document.querySelector("#title").textContent = title;
document.title = title + " · BeMeshLink";

async function request(path, options = {}) {
  const response = await fetch(api + path, {cache: "no-store", ...options});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function table(headers, rows, empty) {
  if (!rows.length) {
    const message = document.createElement("p");
    message.textContent = empty;
    return message;
  }
  const element = document.createElement("table");
  const heading = element.createTHead().insertRow();
  for (const header of headers) {
    const column = document.createElement("th");
    column.scope = "col";
    column.textContent = header;
    heading.append(column);
  }
  const body = element.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) line.insertCell().textContent = value;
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
    label.textContent = states[state];
    amount.textContent = count;
    panel.append(label, amount);
    return panel;
  }));
  document.querySelector("#worker-list").replaceChildren(table(["Alias", "État"],
    data.workers.map(w => [w.alias, states[w.state]]), "Aucun worker affiché."));
  document.querySelector("#tasks").replaceChildren(table(["Catégorie", "État", "Tâches"],
    data.tasks.map(job => [job.category === "coverage-histogram-v1" ? "Contrôle de la couverture"
      : job.category === "coverage-tile-v1" ? "Carte de couverture nationale" : job.category,
      states[job.status], job.count]), "Aucune tâche à afficher."));
  status.textContent = "États arrêtés à " + new Date(data.updated_at * 1000).toLocaleTimeString("fr-BE", {
    hour: "2-digit", minute: "2-digit",
  });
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
      return [title, table(["Pseudo", "Points"], rows.filter(row => row.resource === resource)
        .map(row => [row.nickname, row.points]), "Aucun score pour cette période.")];
    }));
  } else {
    scores.replaceChildren(table(["Pseudo", "Points"], rows.map(row => [row.nickname, row.points]),
      "Aucun score pour cette période."));
  }
  const start = new Date(data.starts * 1000).toLocaleDateString("fr-BE", {timeZone: "UTC"});
  const end = new Date(data.ends * 1000 - 1).toLocaleDateString("fr-BE", {timeZone: "UTC"});
  status.textContent = start + " au " + end + " (UTC)";
}

function refresh() {
  return (board === "workers" ? refreshWorkers() : refreshScores())
    .catch(error => { status.textContent = error.message; });
}

async function init() {
  const data = await request("features");
  for (const [url, [feature, label]] of Object.entries(pages)) {
    if (!data.features.includes(feature)) continue;
    const link = document.createElement("a");
    link.href = url;
    link.textContent = label;
    if (url === here) link.setAttribute("aria-current", "page");
    document.querySelector("#links").append(link);
  }
  if (board === "workers") {
    document.querySelector("#workers").hidden = false;
  } else {
    document.querySelector("#ranking").hidden = false;
    document.querySelector("#rule").textContent = rules[board];
    document.querySelector("#credential-name").textContent = board === "compute" ? "Jeton du worker" : "Clé d’ingestion individuelle BeMeshLink";
    document.querySelector("#credentials-help").textContent = board === "compute"
      ? "Avec le jeton de votre worker, remplacez son alias par un pseudo, ou retirez-le du classement et de la page Workers. Pour y revenir, choisissez un pseudo."
      : "Avec une clé personnelle BeMeshLink, remplacez votre alias par un pseudo, ou sortez du classement. Pour y revenir, choisissez un pseudo. Vos relevés restent enregistrés : la vue Wardriving permet de les télécharger ou de les effacer.";
    document.querySelector("#profile-summary").textContent = board === "compute"
      ? "Changer le pseudo de mon worker, ou le retirer" : "Changer mon pseudo, ou me retirer";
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
  if (!token || (!withdraw && !nickname)) {
    feedback.textContent = "Saisissez votre identifiant de contribution et votre pseudo.";
    return;
  }
  credential.value = "";
  try {
    await request(board + "/profile", {
      method: "POST",
      headers: {"Content-Type": "application/json", "Authorization": "Bearer " + token},
      body: JSON.stringify({nickname, withdraw}),
    });
    feedback.textContent = withdraw ? "C’est fait : vous n’apparaissez plus au classement." : "Votre pseudo a été enregistré.";
    await refresh();
  } catch (error) {
    feedback.textContent = error.message;
  }
});
init().catch(error => { status.textContent = error.message; });
