"use strict";

const $ = (id) => document.getElementById(id);
const region = $("region");
const version = $("version");
const compare = $("compare");
const group = $("group");
const status = $("status");
const colors = ["#006a60", "#4645a0"];
const metricNames = ["Pings", "Effectif pondéré", "Brier ↓", "Log-loss ↓", "AUC ↑", "ECE ↓"];
const number = new Intl.NumberFormat("fr-BE", { maximumFractionDigits: 3 });
const percent = new Intl.NumberFormat("fr-BE", { style: "percent", maximumFractionDigits: 1 });
const date = new Intl.DateTimeFormat("fr-BE", { dateStyle: "short", timeStyle: "short", timeZone: "UTC" });
const fmt = (value) => Number.isFinite(value) ? number.format(value) : "—";
const pct = (value) => Number.isFinite(value) ? percent.format(value) : "—";
const label = (item) => `v${item.version} · ${date.format(item.computed_at * 1000)} UTC · ${item.sha256.slice(0, 7)}`;
const snapshotUrl = (revision) => `snapshots/${encodeURIComponent(revision)}.json`;
const loaded = new Map();
let entries = [];
let selected = [];
let pending = 0;

async function readJson(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`${response.status} ${path}`);
  return response.json();
}

function options(select, choices) {
  select.replaceChildren(...choices.map(([value, name]) => new Option(name, value)));
}

function table(host, header, rows) {
  if (!rows.length) {
    host.textContent = "Aucun résultat pour cette sélection.";
    return;
  }
  const element = document.createElement("table");
  const heading = element.createTHead().insertRow();
  for (const name of header) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = name;
    heading.append(cell);
  }
  const body = element.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.insertCell().textContent = value;
  }
  host.replaceChildren(element);
}

function scores(metrics = {}) {
  return ["n", "n_effective", "brier", "log_loss", "auc", "ece"].map((key) => fmt(metrics[key]));
}

function renderDetail() {
  const postures = { street: "Rue", window: "Fenêtre", roof: "Toit" };
  const labels = { device: "Posture", campaign: "Jour UTC", distance: "Distance" };
  const rows = selected.flatMap(({ entry, snapshot }) => {
    const validation = snapshot.validation;
    const groups = {
      device: () => Object.entries(validation.by_device).map(([key, m]) => [postures[key], m]),
      campaign: () => validation.campaigns.map((m) => [m.day, m]),
      distance: () => validation.by_distance.map((m) => [
        m.km[1] == null ? `≥ ${m.km[0]} km` : `${m.km[0]}–${m.km[1]} km`, m,
      ]),
    };
    return groups[group.value]().map(([name, m]) => [label(entry), name, ...scores(m)]);
  });
  table($("detail"), ["Version", labels[group.value], ...metricNames], rows);
}

function drawChart() {
  const series = selected.map(({ snapshot }) => snapshot.validation.overall.reliability);
  const hasData = series.some((bins) => bins.length);
  $("chart").hidden = !hasData;
  $("empty-chart").hidden = hasData;
  if (!hasData || $("results").hidden) return;
  const canvas = $("reliability");
  const { width, height } = canvas.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  ctx.font = "12px system-ui";
  const x = (p) => 64 + p * (width - 84);
  const y = (p) => height - 42 - p * (height - 60);
  const line = (x1, y1, x2, y2) => {
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  };
  ctx.fillStyle = "#465563";
  ctx.strokeStyle = "#dce4e7";
  for (const t of [0, .25, .5, .75, 1]) {
    line(x(0), y(t), x(1), y(t));
    line(x(t), y(0), x(t), y(1));
    ctx.textAlign = "center";
    ctx.fillText(pct(t), x(t), height - 26);
    ctx.textAlign = "right";
    ctx.fillText(pct(t), x(0) - 6, y(t) + 4);
  }
  ctx.textAlign = "center";
  ctx.fillText("Probabilité prédite", x(.5), height - 7);
  ctx.save();
  ctx.translate(12, y(.5));
  ctx.rotate(-Math.PI / 2);
  ctx.fillText("Taux observé", 0, 0);
  ctx.restore();
  ctx.strokeStyle = "#465563";
  ctx.setLineDash([4, 4]);
  line(x(0), y(0), x(1), y(1));
  ctx.setLineDash([]);
  series.forEach((bins, index) => {
    ctx.strokeStyle = ctx.fillStyle = colors[index];
    for (const bin of bins) {
      const px = x(bin.predicted);
      line(px, y(bin.ci95[0]), px, y(bin.ci95[1]));
      ctx.beginPath();
      ctx.arc(px, y(bin.observed), 4, 0, Math.PI * 2);
      ctx.fill();
    }
  });
  const rows = series.flatMap((bins, i) => bins.map((bin) => [
    label(selected[i].entry), pct(bin.predicted), pct(bin.observed), fmt(bin.n),
    bin.ci95.map(pct).join(" – "),
  ]));
  $("legend").replaceChildren(...selected.flatMap(({ entry }, index) => {
    if (!series[index].length) return [];
    const item = document.createElement("li");
    item.style.setProperty("--swatch", colors[index]);
    item.textContent = label(entry);
    return [item];
  }));
  table($("bins"), ["Version", "Prédiction", "Observation", "Pings", "Intervalle"], rows);
}

async function gridBytes(grid) {
  const raw = Uint8Array.from(atob(grid.data), (char) => char.charCodeAt(0));
  if (grid.encoding !== "zlib-up") return raw;
  const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate"));
  const bytes = new Uint8Array(await new Response(stream).arrayBuffer());
  for (let i = grid.size; i < bytes.length; i++) bytes[i] += bytes[i - grid.size];
  return bytes;
}

async function probability(item, lat, lon) {
  const { coverage, source } = item.snapshot;
  const grid = coverage.grid;
  if (!grid.data) return "Carte indisponible";
  const x = (lon - source.region.lon) * 111.32 * Math.cos(source.region.lat * Math.PI / 180);
  const y = (lat - source.region.lat) * 110.574;
  const col = Math.floor(x / grid.step_km + grid.size / 2);
  const row = Math.floor(grid.size / 2 - y / grid.step_km);
  if (col < 0 || row < 0 || col >= grid.size || row >= grid.size) return "Hors de la grille";
  item.bytes ??= gridBytes(grid);
  const bytes = await item.bytes;
  const value = bytes[row * grid.size + col];
  return value <= 250 ? pct(value / 250) : "Maille sans prédiction";
}

let lookupRun = 0;
async function lookup() {
  const run = ++lookupRun;
  const lat = Number($("lat").value.trim().replace(",", "."));
  const lon = Number($("lon").value.trim().replace(",", "."));
  const host = $("predictions");
  if (!$("lat").value.trim() || !$("lon").value.trim() || !Number.isFinite(lat) || !Number.isFinite(lon)
      || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
    host.textContent = "Saisissez une latitude de −90 à 90 et une longitude de −180 à 180.";
    return;
  }
  const rows = await Promise.all(selected.map(async (item) => {
    const line = document.createElement("p");
    const result = document.createElement("strong");
    result.textContent = await probability(item, lat, lon).catch(() => "Lecture de la grille impossible");
    line.append(`${label(item.entry)} · `, result);
    return line;
  }));
  if (run === lookupRun) host.replaceChildren(...rows);
}

function render() {
  const missing = selected.filter(({ snapshot }) => !snapshot.validation.ok);
  $("availability").textContent = missing.length ? missing.map(({ entry, snapshot }) =>
    `${label(entry)} · ${snapshot.validation.reason === "no-frozen-grid"
      ? "Aucune carte de référence disponible." : "En attente de mesures prospectives admissibles."}`).join(" ") : "";
  table($("summary"), ["Version", ...metricNames], selected.map(({ entry, snapshot }) => [
    label(entry), ...scores(snapshot.validation.overall),
  ]));
  table($("learned"), ["Version", "Pings wardriving", "Couche apprise sur la carte", "Liens d’entraînement", "Log-loss croisé calibré"],
    selected.map(({ entry, snapshot }) => [
      label(entry), fmt(snapshot.wardrive.counts.n),
      snapshot.coverage.learned.ok ? (snapshot.coverage.learned.applied ? "Active" : "Inactive") : "—",
      fmt(snapshot.learned.n_links), fmt(snapshot.wardrive.scores.cross_validated?.calibrated?.log_loss),
    ]));
  $("download").href = snapshotUrl(version.value);
  $("download").hidden = false;
  $("results").hidden = false;
  renderDetail();
  drawChart();
  lookup();
}

async function load(resetCoordinates = false, requestedCompare = compare.value) {
  const ticket = ++pending;
  ++lookupRun;
  const revisions = entries.filter((entry) => entry.region === region.value);
  const alternatives = revisions.filter((entry) => entry.revision !== version.value);
  options(compare, [["", "Aucune comparaison"], ...alternatives.map((entry) => [entry.revision, label(entry)])]);
  compare.value = alternatives.some((entry) => entry.revision === requestedCompare) ? requestedCompare : "";
  compare.disabled = !alternatives.length;
  const url = new URL(location.href);
  url.search = new URLSearchParams({ version: version.value, ...(compare.value ? { compare: compare.value } : {}) });
  history.replaceState(null, "", url);
  $("results").hidden = true;
  $("download").hidden = true;
  status.textContent = "Chargement de la sélection…";
  try {
    const items = await Promise.all([version.value, compare.value].filter(Boolean).map(async (revision) => {
      if (!loaded.has(revision)) {
        const snapshot = await readJson(snapshotUrl(revision));
        if (snapshot.schema_version !== 1) throw new Error("Unsupported snapshot schema");
        loaded.set(revision, { snapshot, entry: revisions.find((item) => item.revision === revision) });
      }
      return loaded.get(revision);
    }));
    if (ticket !== pending) return;
    selected = items;
    if (resetCoordinates) {
      $("lat").value = selected[0].snapshot.source.region.lat.toFixed(5);
      $("lon").value = selected[0].snapshot.source.region.lon.toFixed(5);
    }
    status.textContent = "";
    render();
  } catch {
    if (ticket === pending) {
      $("results").hidden = true;
      $("download").hidden = true;
      status.textContent = "Impossible d’ouvrir cette sélection. Rechargez la page pour réessayer.";
    }
  }
}

function chooseRegion(revision, previous) {
  const regional = entries.filter((item) => item.region === region.value);
  options(version, regional.map((item) => [item.revision, label(item)]));
  if (regional.some((item) => item.revision === revision)) version.value = revision;
  load(true, previous);
}

region.addEventListener("change", () => chooseRegion());
version.addEventListener("change", () => load());
compare.addEventListener("change", () => load());
group.addEventListener("change", renderDetail);
$("lookup").addEventListener("submit", (event) => {
  event.preventDefault();
  lookup();
});
new ResizeObserver(drawChart).observe($("reliability"));

async function init() {
  try {
    entries = await readJson("snapshots/index.json");
    if (!entries.length) {
      status.textContent = "Aucun instantané publié.";
      return;
    }
    const query = new URLSearchParams(location.search);
    const requested = entries.find((item) => item.revision === query.get("version"));
    const regions = new Map(entries.map((item) => [item.region, item.label]));
    options(region, [...regions]);
    region.value = (requested || entries[0]).region;
    region.disabled = regions.size < 2;
    version.disabled = false;
    chooseRegion(requested?.revision, query.get("compare"));
  } catch {
    status.textContent = "Le catalogue des instantanés est indisponible. Rechargez la page pour réessayer.";
  }
}

init();
