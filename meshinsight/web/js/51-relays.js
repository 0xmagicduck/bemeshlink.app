  // -------------------------------------------------------------- simple relays
  // The region's repeaters as cards in plain words, problems first.
  function every(rateH) {
    if (!(rateH > 0)) return null;
    const min = 60 / rateH;
    return min < 1 ? `${fmt(Math.max(5, Math.round(min * 12) * 5), 0)} s` : min < 90 ? `${fmt(min, 0)} min` : `${fmt(min / 60, 1)} h`;
  }
  function relayStory(n) {
    const usual = every(n.rate_h);
    switch (n.status) {
      case "up": return usual ? tr`Relays normally, about every ${usual}. Last relay ${ago(n.gap_h)} ago.` : tr`Relays normally. Last relay ${ago(n.gap_h)} ago.`;
      case "uncertain": return usual ? tr`Quieter than usual: silent for ${ago(n.gap_h)} while it usually relays every ${usual}.` : tr`Quieter than usual: silent for ${ago(n.gap_h)}.`;
      case "likely-down": return usual ? tr`Silent for ${ago(n.gap_h)} while it usually relays every ${usual}: probably out of service.` : tr`Silent for ${ago(n.gap_h)}: probably out of service.`;
      case "down": return usual ? tr`Silent for ${ago(n.gap_h)} while it usually relays every ${usual}: out of service.` : tr`Silent for ${ago(n.gap_h)}: out of service.`;
      case "idle": return tr`Announces itself (last advert ${ago(n.last_advert_h)} ago) but no relayed message has been seen.`;
      default: return tr`No sign of life for ${ago(n.last_advert_h ?? n.gap_h)}.`;
    }
  }
  const RELAY_GROUPS = [
    { key: "problems", title: tr("Need attention"), statuses: ["down", "likely-down"] },
    { key: "quiet", title: tr("Quieter than usual"), statuses: ["uncertain"] },
    { key: "working", title: tr("Working normally"), statuses: ["up"] },
    { key: "idle", title: tr("Advert only"), statuses: ["idle"] },
    { key: "retired", title: tr("Gone for more than 72 h"), statuses: ["retired"], folded: true },
  ];
  function relaysView() {
    const input = $("#rel-q");
    input.value = route.params.q || "";
    const draw = () => {
      const q = searchKey(input.value.trim());
      const nodes = D.nodes.filter((n) => n.region && (!q || searchKey(n.name).includes(q) || n.pk.startsWith(q)));
      $("#rel-count").textContent = tr`${fmt(nodes.length, 0)} results`;
      $("#rel-list").innerHTML = RELAY_GROUPS.map((g) => {
        const items = nodes.filter((n) => g.statuses.includes(n.status)).sort((a, b) => b.importance - a.importance);
        if (!items.length) return "";
        const cards = items.map((n) => `<li><button type="button" class="relay-card" data-pk="${esc(n.pk)}">
          <span class="relay-head"><b>${esc(n.name)}</b>${pill(n.status)}</span>
          <span class="relay-story">${esc(relayStory(n))}</span>
          ${n.up7 === null || n.up7 === undefined ? "" : `<span class="relay-up muted">${esc(tr`In service ${pct(n.up7, n.up7 > 0.99 && n.up7 < 1 ? 1 : 0)} of the last 7 days`)}</span>`}
          ${n.articulation ? `<span class="tag">${esc(tr("links part of the mesh alone"))}</span>` : ""}</button></li>`).join("");
        const head = `${esc(g.title)} <span class="muted">${fmt(items.length, 0)}</span>`;
        return g.folded && !q ? `<details class="relay-group"><summary><h3>${head}</h3></summary><ul class="relay-cards">${cards}</ul></details>`
          : `<section class="relay-group"><h3>${head}</h3><ul class="relay-cards">${cards}</ul></section>`;
      }).join("") || emptyNote(tr("No repeater matches this search."));
    };
    input.oninput = () => { setParams({ q: input.value.trim() }); draw(); };
    $("#rel-list").onclick = (ev) => { const b = ev.target.closest("[data-pk]"); if (b) openNode(b.dataset.pk); };
    draw();
  }
