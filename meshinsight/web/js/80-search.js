  // -------------------------------------------------------------------- search
  // Ctrl+K, "/" or the header button: repeaters by name or key prefix, observers, views, packets by hash.
  const searchBox = $("#search"), searchInput = $("#search-q"), searchList = $("#search-results");
  let searchHits = [], searchIndex = 0;
  function searchEntries() {
    // views of the current mode first; Expert views stay findable from Simple mode
    const seen = new Set();
    const views = [...visibleTabs(), ...allTabs.filter((b) => b.dataset.for !== mode)].filter((b) => !seen.has(b.dataset.tab) && seen.add(b.dataset.tab))
      .map((b) => ({ kind: "view", id: b.dataset.tab, name: b.textContent.trim(), sub: b.dataset.for === mode ? tr("View") : tr("View · Expert mode") }));
    const nodes = D.nodes.map((n) => ({ kind: "node", id: n.pk, name: n.name, sub: `${st(n.status).label} · ${n.pk.slice(0, 8)}${n.region ? "" : " · " + tr("outside the region")}`, rank: (n.region ? 2 : 1) + n.importance }));
    const observers = D.observers.filter((o) => !NODES.has(o.id)).map((o) => ({ kind: "observer", id: o.id, name: o.name, sub: tr("Observer") + " · " + o.id.slice(0, 8), rank: 0.5 }));
    const packets = packetsLoaded && packetsLoaded.packets ? packetsLoaded.packets.map((p) => ({ kind: "packet", id: p.h, name: `${packetType(p.type)} · ${clockTime(p.t)}`, sub: tr("Packet") + " · " + p.h.slice(0, 12), rank: 0 })) : [];
    return [...views, ...nodes, ...observers, ...packets];
  }
  function runSearch() {
    const entries = searchEntries();
    const q = searchKey(searchInput.value.trim());
    // a packet hash: the packet list is fetched on demand, then the search runs again
    if (!packetsLoaded && /^[0-9a-f]{6,}$/.test(q)) loadPackets().then((P) => { if (P && searchBox.open) runSearch(); });
    const score = (e) => {
      if (!q) return e.kind === "view" ? 1 : 0;
      const name = searchKey(e.name);
      if (name.startsWith(q) || e.id.startsWith(q)) return 3 + (e.rank || 0);
      if (name.includes(q)) return 2 + (e.rank || 0);
      return 0;
    };
    searchHits = entries.map((e) => [score(e), e]).filter(([v]) => v > 0).sort((a, b) => b[0] - a[0]).slice(0, 12).map(([, e]) => e);
    searchIndex = 0;
    drawHits();
  }
  function drawHits() {
    searchList.innerHTML = searchHits.length ? searchHits.map((e, i) => `<li role="option" id="hit-${i}" aria-selected="${i === searchIndex}" data-i="${i}"><b>${esc(e.name)}</b><span class="muted">${esc(e.sub)}</span></li>`).join("")
      : `<li class="muted" role="option" aria-disabled="true">${esc(tr("No results"))}</li>`;
    searchInput.setAttribute("aria-activedescendant", searchHits.length ? `hit-${searchIndex}` : "");
    $(`#hit-${searchIndex}`)?.scrollIntoView({ block: "nearest" });
  }
  function choose(e) {
    if (!e) return;
    searchBox.close();
    if (e.kind === "view") navigate(e.id);
    else if (e.kind === "packet") navigate("packets", { h: e.id });
    else openNode(e.id);
  }
  function openSearch() {
    closeMenu();
    if (!searchBox.open) searchBox.showModal();
    searchInput.value = "";
    runSearch();
    searchInput.focus();
  }
  searchInput.addEventListener("input", runSearch);
  searchInput.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      if (!searchHits.length) return;
      searchIndex = (searchIndex + (ev.key === "ArrowDown" ? 1 : searchHits.length - 1)) % searchHits.length;
      drawHits();
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      choose(searchHits[searchIndex]);
    }
  });
  searchList.addEventListener("click", (ev) => { const li = ev.target.closest("li[data-i]"); if (li) choose(searchHits[+li.dataset.i]); });
  searchBox.addEventListener("click", (ev) => { if (ev.target === searchBox) searchBox.close(); });
  $("#search-open").addEventListener("click", openSearch);
  document.addEventListener("keydown", (ev) => {
    const typing = ev.target.closest?.("input, textarea, select, [contenteditable]");
    if ((ev.key === "k" && (ev.ctrlKey || ev.metaKey)) || (ev.key === "/" && !typing && !ev.ctrlKey && !ev.metaKey && !ev.altKey)) {
      ev.preventDefault();
      openSearch();
    }
  });
