// Tropo forecast page: draws tropo.json (tropo.py), refreshed by each analysis, on a map without tiles.
(() => {
  const T = (s) => TROPO_MESSAGES[s] || s;
  const $ = (id) => document.getElementById(id);
  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  const LOCALE = { fr: "fr-BE", nl: "nl-BE", en: "en-GB" }[PAGE_LANG];
  const moment = (t) => new Intl.DateTimeFormat(LOCALE, { weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Brussels" }).format(t * 1000);
  const NAMES = [T("Low"), T("Medium"), T("High"), T("Duct possible")];
  const CITIES = [[T("Brussels"), 50.85, 4.35], [T("Antwerp"), 51.22, 4.4], [T("Ostend"), 51.22, 2.92], [T("Liège"), 50.63, 5.57], [T("Lille"), 50.63, 3.06],
    [T("Luxembourg"), 49.61, 6.13], [T("Rotterdam"), 51.92, 4.48], [T("Cologne"), 50.94, 6.96], [T("Reims"), 49.26, 4.03], [T("Amiens"), 49.89, 2.3]];
  const MINOR = new Set([T("Reims"), T("Amiens"), T("Antwerp"), T("Cologne")]);
  const HORIZON_S = 72 * 3600;

  const levelOf = (value, levels) => levels.filter((from) => value >= from).length;

  // the index between the points of the grid (bilinear), null where a corner is unknown
  function at(grid, values, lat, lon) {
    const y = Math.min(Math.max((lat - grid.south) / grid.step, 0), grid.rows - 1), x = Math.min(Math.max((lon - grid.west) / grid.step, 0), grid.cols - 1);
    const i = Math.min(Math.floor(y), grid.rows - 2), j = Math.min(Math.floor(x), grid.cols - 2), v = y - i, u = x - j, k = i * grid.cols + j;
    const [a, b, c, d] = [values[k], values[k + 1], values[k + grid.cols], values[k + grid.cols + 1]];
    if (a == null || b == null || c == null || d == null) return null;
    return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v;
  }

  // the steps still to come, the current one included
  const upcoming = (doc, now) => doc.times.map((_, i) => i).filter((i) => doc.times[i] > now - doc.step_h * 3600 && doc.times[i] <= now + HORIZON_S);

  function say(kind, text) {
    $("tr-state").dataset.kind = kind;
    $("tr-state").textContent = text;
  }

  function show(doc, steps) {
    const { grid, levels } = doc, height = (grid.rows - 1) * grid.step, width = (grid.cols - 1) * grid.step;
    const known = steps.filter((i) => doc.belgium[i] != null);
    const best = known.reduce((a, b) => (doc.belgium[b] > doc.belgium[a] ? b : a), known[0]);
    const canvas = $("tr-field"), pen = canvas.getContext("2d"), step = $("tr-step");
    const svg = (name, attributes, text) => {
      const node = document.createElementNS("http://www.w3.org/2000/svg", name);
      for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
      node.textContent = text ?? "";
      return node;
    };

    function draw() {
      const i = steps[+step.value], values = doc.values[i], over = doc.belgium[i];
      const said = over == null ? T("No figure for this time") : fill(T("Over Belgium: {level}, index {value}"), { level: NAMES[levelOf(over, levels)].toLowerCase(), value: over });
      const inks = [0, 1, 2, 3].map((n) => getComputedStyle($("tr-key").children[n].firstChild).backgroundColor);
      pen.clearRect(0, 0, canvas.width, canvas.height);
      for (let y = 0; y < canvas.height; y += 2) for (let x = 0; x < canvas.width; x += 2) {
        const value = at(grid, values, grid.south + height * (1 - (y + 1) / canvas.height), grid.west + width * (x + 1) / canvas.width);
        if (value == null) continue;
        pen.fillStyle = inks[levelOf(Math.round(value), levels)];
        pen.fillRect(x, y, 2, 2);
      }
      $("tr-cities").replaceChildren(...CITIES.map(([name, lat, lon]) => {
        const x = (lon - grid.west) / width * 1000, y = (grid.south + height - lat) / height * 790, value = at(grid, values, lat, lon);
        const place = svg("g", { class: MINOR.has(name) ? "is-minor" : "" }), left = x > 780;
        const label = svg("text", { x: left ? x - 12 : x + 12, y: y + 9, "text-anchor": left ? "end" : "start" }, name + " ");
        label.append(svg("tspan", {}, value == null ? "–" : Math.round(value)));
        place.append(svg("circle", { cx: x, cy: y, r: 5 }), label);
        return place;
      }));
      $("tr-when").textContent = moment(doc.times[i]);
      $("tr-now").textContent = said;
      $("tr-map").setAttribute("aria-label", `${moment(doc.times[i])}. ${said}`);
      step.setAttribute("aria-valuetext", `${moment(doc.times[i])}. ${said}`);
      $("tr-prev").disabled = +step.value === 0;
      $("tr-next").disabled = +step.value === steps.length - 1;
    }

    $("tr-key").replaceChildren(...NAMES.map((name, n) => {
      const item = document.createElement("li"), swatch = document.createElement("i");
      swatch.style.background = `var(--tr-${n})`;
      item.append(swatch, `${name} (${n === 0 ? `< ${levels[0]}` : n === levels.length ? `≥ ${levels[n - 1]}` : `${levels[n - 1]}–${levels[n] - 1}`})`);
      return item;
    }));
    if (best != null) $("tr-best").textContent = fill(T("Strongest over Belgium: {when} ({level}, index {value})."),
      { when: moment(doc.times[best]), level: NAMES[levelOf(doc.belgium[best], levels)].toLowerCase(), value: doc.belgium[best] });
    $("tr-far").hidden = doc.far == null;
    $("tr-far-text").textContent = fill(T("Unusual links beyond {km} km in the last {hours} hours: {n}. A link counts when it is heard on one day in three at most."),
      { km: doc.far_km, hours: doc.window_h, n: doc.far });
    $("tr-made").textContent = fill(T("Forecast computed {when}, renewed about every six hours."), { when: moment(doc.generated) });
    step.max = steps.length - 1;
    step.oninput = draw;
    for (const [id, by] of [["tr-prev", -1], ["tr-next", 1]]) $(id).onclick = () => { step.value = +step.value + by; draw(); };
    $("tr-state").hidden = true;
    $("tr-view").hidden = false;
    draw();
  }

  globalThis.tropo = { at, levelOf, upcoming };      // tests/js/tropo.mjs
  if (!globalThis.document) return;
  fetch("tropo.json", { cache: "no-cache" }).then((answer) => (answer.ok ? answer.json() : Promise.reject(new Error(answer.status)))).then((doc) => {
    const steps = upcoming(doc, Date.now() / 1000);
    if (steps.length) show(doc, steps);
    else say("warn", T("The last forecast is over and the next one has not arrived. Come back in an hour."));
  }).catch(() => say("error", T("The forecast is not available right now. Try again in half an hour.")));
})();
