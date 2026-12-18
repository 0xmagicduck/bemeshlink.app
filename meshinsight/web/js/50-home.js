  // ---------------------------------------------------------------- simple home
  // A title block over the atlas, like the cartouche of a printed map: the area, its state, three
  // readings and what needs attention. render.py writes the same figures into the page so they
  // show before the report is parsed; this redraws them with their notes.
  const LEVEL = {
    ok: { label: tr("Working well"), status: "up" },
    warn: { label: tr("Some problems"), status: "uncertain" },
    bad: { label: tr("Badly disrupted"), status: "down" },
  };
  function home() {
    const S = D.summary;
    $("#home-findings").hidden = !S;
    if (!S) {
      $("#home-state").textContent = tr("No summary in this report.");
      $("#home-kpis").innerHTML = "";
      homeStageSwitch();
      return;
    }
    const level = LEVEL[S.level] ? S.level : "warn";
    const state = $("#home-state");
    state.dataset.level = level;
    state.innerHTML = `${glyph(LEVEL[level].status, 14)}<span>${esc(LEVEL[level].label)}</span>`;
    const readout = (label, figure, note, extra = "") => `<div class="readout"><dt>${label}</dt><dd class="figure">${figure}</dd><dd class="readout-note">${note}</dd>${extra}</div>`;
    const people = S.coverage_people != null;
    $("#home-kpis").innerHTML = [
      readout(`${term("repeater", tr("Repeaters"))} ${esc(tr("in service"))}`, `${fmt(S.repeaters_up, 0)}<small>/ ${fmt(S.repeaters_in_service, 0)}</small>`,
        esc(S.repeaters_down ? tr`${S.repeaters_down} probably down, ${S.repeaters_uncertain} quieter than usual` : S.repeaters_uncertain ? tr`${S.repeaters_uncertain} quieter than usual` : tr("All the others work normally"))),
      // residents first where the population grid covers the area: people, not fields, carry radios
      readout(term("coverage", people ? tr("Residents covered") : tr("Estimated coverage")), pct(people ? S.coverage_people : S.coverage_share),
        esc(people ? tr`${pct(S.coverage_share)} of the area, for a handheld in the street` : tr("For a handheld radio at street level"))),
      readout(esc(tr("Relays in the last hour")), fmt(S.relays_1h, 0), esc(tr("By the repeaters of the mesh")), hourBars()),
    ].join("");
    $("#home-areas").innerHTML = homeAreas(S.areas);
    $("#home-radio").innerHTML = radioSheet();
    // the findings render.py wrote stay in place and only gain their bodies: the titles are the
    // largest text of the first paint, and redrawing them would repaint it once the report is read
    const list = $("#home-problems"), title = (p) => p["simple_title_" + document.documentElement.lang] || p.simple_title;
    const body = (p) => `<div class="finding-body"><p>${esc(p["action_" + document.documentElement.lang] || p.action)}</p>${p.nodes.length ? `<ul class="finding-links">${p.nodes.slice(0, 6).map((pk) => `<li><button type="button" class="nlink" data-pk="${esc(pk)}">${glyph(NODES.get(pk)?.status || "idle", 11)}${esc(nameOf(pk))}</button></li>`).join("")}</ul>` : ""}</div>`;
    const painted = [...list.children];
    if (S.problems.length && painted.length === S.problems.length && painted.every((li, i) => li.querySelector(".finding-title")?.textContent === title(S.problems[i]))) {
      painted.forEach((li, i) => { li.querySelector(".finding-body")?.remove(); li.querySelector("details").insertAdjacentHTML("beforeend", body(S.problems[i])); });
    } else {
      list.innerHTML = S.problems.length ? S.problems.map((p) => `<li class="finding ${p.severity === "critical" ? "is-critical" : "is-warning"}">
        <details><summary><span class="finding-mark" aria-hidden="true"></span><span class="finding-title">${esc(title(p))}</span></summary>${body(p)}</details></li>`).join("")
        : `<li class="finding is-good"><b>${esc(tr("Nothing needs attention"))}</b><p>${esc(tr("No problem that concerns everyone right now."))}</p></li>`;
    }
    $("#home-problems").onclick = (ev) => { const b = ev.target.closest("button[data-pk]"); if (b) openNode(b.dataset.pk); };
    homeStageSwitch();
  }
  // relays per hour over the report window (traffic.series.region_relays), the last bar is now
  function hourBars() {
    const series = D.traffic?.series?.region_relays || [];
    if (series.length < 2) return "";
    const peak = Math.max(1, ...series), w = 4, gap = 1, h = 26;
    const bars = series.map((v, i) => `<rect x="${i * (w + gap)}" y="${(h - h * v / peak).toFixed(1)}" width="${w}" height="${(h * v / peak).toFixed(1)}"/>`).join("");
    return `<dd class="hour-bars"><svg viewBox="0 0 ${series.length * (w + gap) - gap} ${h}" preserveAspectRatio="none" role="img" aria-label="${esc(tr`Relays per hour over the last ${series.length} hours, peak ${fmt(peak, 0)}`)}">${bars}</svg>
      <span>${esc(tr`${series.length} h ago`)}</span><span>${esc(tr`peak ${fmt(peak, 0)} / h`)}</span><span>${esc(tr("now"))}</span></dd>`;
  }
  // the radio settings the analysis decoded, set in the margin like a chart's projection note
  function radioSheet() {
    const p = D.meta.radio?.preset;
    if (!p) return "";
    const item = (label, value) => `<div><dt>${esc(label)}</dt><dd>${value}</dd></div>`;
    return item(tr("Frequency"), `${fmt(p.mhz, 3)} MHz`) + item(tr("Bandwidth"), `${fmt(p.bw_khz, 1)} kHz`) +
      item(tr("Spreading factor"), `SF${p.sf}`) + item(tr("Coding rate"), `CR${p.cr}`) + item(tr("Window"), `${fmt(D.meta.window_h, 0)} h`);
  }
  // Where the repeaters are, one level below the area the site covers (the three regions for
  // Belgium): the country-wide figures hide that most of the mesh lives in a few places.
  function homeAreas(areas) {
    if (!areas?.length || areas.length < 2) return "";
    const most = Math.max(...areas.map((a) => a.in_service));
    // the area's health score (health.py), opening its detail in the Regions view
    const score = (a) => { const s = D.areas?.[a.code]; return s?.value == null ? "" : `<a class="area-score-link" href="#regions?area=${encodeURIComponent(a.code)}" title="${esc(tr("Health score"))}">${fmt(s.value, 0)}</a>`; };
    return `<table class="home-areas"><caption>${esc(D.meta.region.code === "be" ? tr("Repeaters up by region") : tr("Repeaters up by province"))}</caption>
      <thead><tr><td></td><td></td><th scope="col" class="num">${esc(tr("Up"))}</th><th scope="col" class="num">${esc(tr("Health score"))}</th></tr></thead><tbody>${areas.map((a) => `<tr>
      <th scope="row">${esc(placeName(a))}</th>
      <td><span class="area-bar" style="--total:${(a.in_service / most).toFixed(3)};--up:${(a.up / a.in_service).toFixed(3)}" aria-hidden="true"></span></td>
      <td class="num">${fmt(a.up, 0)}<small>/ ${fmt(a.in_service, 0)}</small></td><td class="num">${score(a)}</td></tr>`).join("")}</tbody></table>`;
  }
  // Plan (the atlas) or Relief (3D, drawn from the coverage grid): the reader's choice is kept
  // between visits; Plan stays the keyboard route to every repeater.
  const homeStage = () => (D.coverage?.ok && prefs.get("stage") === "relief" ? "relief" : "plan");
  function homeStageSwitch() {
    const plan = homeStage() === "plan";
    for (const b of document.querySelectorAll("[data-home-view]")) {
      b.setAttribute("aria-pressed", String((b.dataset.homeView === "plan") === plan));
      b.disabled = b.dataset.homeView === "relief" && !D.coverage?.ok;
    }
  }
  function homeStageApply() {
    const shown = ATLAS.view === "home" && homeStage() === "relief";
    $("#home-relief").hidden = !shown;
    $("#relief-hint").hidden = !shown;
    $("#atlas").classList.toggle("is-relief", shown);
    if (shown) relief($("#home-relief"));
    else { RELIEF.stop?.(); atlasControls(); }
  }
  for (const b of document.querySelectorAll("[data-home-view]")) b.addEventListener("click", () => {
    prefs.set("stage", b.dataset.homeView);
    homeStageSwitch();
    homeStageApply();
  });
