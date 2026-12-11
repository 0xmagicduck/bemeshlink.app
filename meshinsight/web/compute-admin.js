const statusLine = document.querySelector("#status");
const states = {
  queued: "En attente", running: "En cours", validated: "Validée", failed: "Échouée",
  quarantined: "En quarantaine", active: "Actif", suspended: "Suspendu", revoked: "Révoqué",
  submitted: "À vérifier", local: "Calculée par le site",
};
// What a 2.48 worker declares on claim: its slots, engine and machine.
const machine = w => {
  if (!w.caps) return "—";
  const c = JSON.parse(w.caps);
  return [c.slots + " slot(s)", c.engine, c.arch, c.cores + " cœurs", Math.round(c.memory_mb / 1024 * 10) / 10 + " Go",
          c.version].filter(Boolean).join(" · ");
};
const date = value => value == null ? "—" : new Date(value * 1000).toLocaleString("fr-BE");

async function get(path, value) {
  const request = {cache: "no-store"};
  if (value) {
    request.method = "POST";
    request.body = JSON.stringify(value);
    request.headers = {"Content-Type": "application/json", "X-BeMesh-Admin": "1"};
  }
  const response = await fetch("/admin/" + path, request);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function button(label, operation) {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  element.addEventListener("click", async () => {
    element.disabled = true;
    try {
      await operation();
      await refresh();
    } catch (error) {
      statusLine.textContent = error.message;
    } finally {
      element.disabled = false;
    }
  });
  return element;
}

function table(container, headers, rows) {
  const element = document.createElement("table");
  const heading = element.createTHead().insertRow();
  for (const header of headers) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = header;
    heading.append(cell);
  }
  const body = element.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) {
      const cell = line.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? "—";
    }
  }
  document.querySelector(container).replaceChildren(element);
}

function actions(items, target) {
  const controls = document.createElement("div");
  for (const [label, action] of items) {
    controls.append(button(label, () => {
      if (action === "revoke" && !window.confirm("Révoquer définitivement ce jeton ?")) return;
      return get("control", {action, target});
    }));
  }
  return controls;
}

async function refresh() {
  const data = await get("state");
  statusLine.textContent = "Actualisé à " + date(data.now);
  const flags = {
    cpu_paused: ["Mettre la file CPU en pause", "Reprendre la file CPU"],
    gpu_paused: ["Mettre la file GPU en pause", "Reprendre la file GPU"],
    community: ["Ouvrir les inscriptions de workers", "Fermer les inscriptions et les workers bénévoles"],
  };
  document.querySelector("#flags").replaceChildren(...Object.entries(data.flags).map(([target, set]) =>
    button(flags[target][Number(set)], () => get("control", {action: "flag", target, enabled: !set}))));
  document.querySelector("#counts").textContent = data.counts.map(row =>
    row.resource.toUpperCase() + " · " + states[row.status] + " " + row.count).join(" | ");
  table("#workers", ["Identifiant", "Alias", "Accès", "Ressource", "Machine", "Tuiles vérifiées / fautes", "État",
                     "Dernier signal", "Actions"],
    data.workers.map(w => [w.id, w.visible ? w.alias : "—", w.trust === "trusted" ? "De confiance" : "Bénévole",
      w.resource.toUpperCase(), machine(w), (w.verified ?? 0) + " / " + (w.strikes ?? 0), states[w.status], date(w.seen),
      actions(w.status === "revoked" ? [] :
        [w.status === "active" ? ["Suspendre", "suspend"] : ["Réactiver", "resume"], ["Révoquer", "revoke"]], w.id)]));
  table("#jobs", ["Unité", "Catégorie", "Ressource", "État", "Tentatives", "Attente", "Calcul", "Dernière erreur", "Action"],
    data.jobs.map(j => [j.id, j.category, j.resource.toUpperCase(), states[j.status], j.attempts,
      j.started == null || j.status === "queued" ? "—" : Math.max(0, Math.round(j.started - j.queued)) + " s",
      j.started == null || j.status === "queued" ? "—" : Math.round((j.ended ?? data.now) - j.started) + " s",
      // A map tile belongs to one map: once the map is published there is nothing to retry.
      j.error, actions(["failed", "quarantined"].includes(j.status) && j.category !== "coverage-tile-v1"
        ? [["Relancer", "retry"]] : [], j.id)]));
  table("#audit", ["Date", "Action", "Cible"], data.audit.map(entry => [date(entry.at), entry.action, entry.target]));
}

async function refreshSite() {
  const {report, reception, wardrive, scans} = await get("site");
  const model = report.model ?? {};
  const labels = {disabled: "Désactivé", unavailable: "Indisponible"};
  const detail = (section, value) => labels[section.status] ?? value;
  table("#site", ["Service", "État"], [
    ["Rapport publié", detail(report, [
      date(report.computed_at), report.version, report.score == null ? null : "score " + report.score,
      report.compute_seconds == null ? null : report.compute_seconds + " s de calcul",
    ].filter(Boolean).join(" · "))],
    ["Collecte mesh", detail(reception, "Dernière réception " + date(reception.latest))],
    ["Modèle radio", detail(report, [
      model.ok ? (model.applied ? "Appliqué" : "Non appliqué") : "Indisponible",
      model.trained == null ? null : "entraîné le " + date(model.trained), model.device, model.reason,
    ].filter(Boolean).join(" · "))],
    ["Wardriving · 24 h", detail(wardrive, wardrive.channels?.map(row =>
      row.via + " · " + row.count + " relevés · " + date(row.latest)).join(" | ") || "Aucun relevé")],
    ["Scans de rue", detail(scans, scans.counts?.map(row =>
      (states[row.state] ?? row.state) + " · " + row.count).join(" | ") || "Aucun scan")],
  ]);
  document.querySelector("#site-status").textContent = "Actualisé à " + date(Date.now() / 1000);
}

async function update() {
  await Promise.allSettled([
    refresh().catch(error => { statusLine.textContent = error.message; }),
    refreshSite().catch(error => {
      document.querySelector("#site-status").textContent = "Échec de l’actualisation · " + error.message;
    }),
  ]);
  setTimeout(update, 5000);
}
update();
