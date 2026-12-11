const statusLine = document.querySelector("#status");
const states = {
  queued: "En attente", running: "En cours", validated: "Validée", failed: "Échouée",
  quarantined: "En quarantaine", active: "Actif", suspended: "Suspendu", revoked: "Révoqué",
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
    community: ["Ouvrir le pilote sur invitation", "Fermer le pilote communautaire"],
  };
  document.querySelector("#flags").replaceChildren(...Object.entries(data.flags).map(([target, set]) =>
    button(flags[target][Number(set)], () => get("control", {action: "flag", target, enabled: !set}))));
  document.querySelector("#counts").textContent = data.counts.map(row =>
    row.resource.toUpperCase() + " · " + states[row.status] + " " + row.count).join(" | ");
  table("#workers", ["Identifiant", "Alias", "Accès", "Ressource", "État", "Dernier signal", "Actions"],
    data.workers.map(w => [w.id, w.visible ? w.alias : "—", w.trust === "trusted" ? "De confiance" : "Bénévole",
      w.resource.toUpperCase(), states[w.status], date(w.seen), actions(w.status === "revoked" ? [] :
        [w.status === "active" ? ["Suspendre", "suspend"] : ["Réactiver", "resume"], ["Révoquer", "revoke"]], w.id)]));
  table("#jobs", ["Unité", "Catégorie", "Ressource", "État", "Tentatives", "Attente", "Calcul", "Dernière erreur", "Action"],
    data.jobs.map(j => [j.id, j.category, j.resource.toUpperCase(), states[j.status], j.attempts,
      j.started == null || j.status === "queued" ? "—" : Math.max(0, Math.round(j.started - j.queued)) + " s",
      j.started == null || j.status === "queued" ? "—" : Math.round((j.ended ?? data.now) - j.started) + " s",
      j.error, actions(["failed", "quarantined"].includes(j.status) ? [["Relancer", "retry"]] : [], j.id)]));
  table("#audit", ["Date", "Action", "Cible"], data.audit.map(entry => [date(entry.at), entry.action, entry.target]));
}

const invite = document.querySelector("#invite");
invite.addEventListener("submit", async event => {
  event.preventDefault();
  const values = new FormData(invite);
  const submit = invite.querySelector("button");
  submit.disabled = true;
  try {
    const data = await get("invite", {trust: values.get("trust"), resource: values.get("resource"),
      visible: values.has("visible")});
    document.querySelector("#token").value = data.token;
    document.querySelector("#invitation").hidden = false;
    document.querySelector("#token").select();
    await refresh();
  } catch (error) {
    statusLine.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});
document.querySelector("#hide-token").addEventListener("click", () => {
  document.querySelector("#token").value = "";
  document.querySelector("#invitation").hidden = true;
});
function update() {
  refresh().catch(error => { statusLine.textContent = error.message; });
}
update();
setInterval(update, 15000);
