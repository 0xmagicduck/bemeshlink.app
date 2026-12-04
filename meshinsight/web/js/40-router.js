  // -------------------------------------------------------------------- router
  // URLs: #view?key=value… (filters, sort, layers) · #node=<public key> (detail over the current
  // view). Old anchors (#overview, #repeaters…) used by notifications and links keep working.
  const VIEWS = {
    overview, repeaters, map: mapView, signal: signalView, radio: radioView, planner: plannerView,
    traffic: trafficView, observers: observersView, quality: qualityView, method: () => {},
  };
  const route = { view: "overview", params: {}, node: null };
  const drawn = {};          // view -> JSON of the params it was drawn with
  const tabs = [...document.querySelectorAll("nav.tabs button")];
  function parseHash(hash = location.hash) {
    const raw = decodeURIComponent(hash.replace(/^#/, ""));
    if (raw === "content") return null;                       // skip link: stay where we are
    if (raw.startsWith("node=")) return { node: raw.slice(5) };
    const [path, query = ""] = raw.split("?");
    return { view: Object.hasOwn(VIEWS, path) ? path : "overview", params: Object.fromEntries(new URLSearchParams(query)) };
  }
  function hashFor(view, params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v !== null && v !== undefined));
    return "#" + view + (q.toString() ? "?" + q : "");
  }
  function syncLanguage() {
    const language = $("#language");
    if (language) language.hash = location.hash.replace(/^#/, "");
  }
  // keep a view's own state (filters, sort, layers) in the URL without a new history entry
  function setParams(patch) {
    for (const [k, v] of Object.entries(patch)) {
      if (v === "" || v === null || v === undefined || v === false) delete route.params[k];
      else route.params[k] = String(v);
    }
    drawn[route.view] = JSON.stringify(route.params);
    if (!route.node) {
      history.replaceState(history.state, "", hashFor(route.view, route.params));
      applied = location.hash;
    }
    syncLanguage();
  }
  function navigate(view, params = {}, replace = false) {
    history[replace ? "replaceState" : "pushState"](null, "", hashFor(view, params));
    applyRoute();
  }
  // a repeater's detail opens over the current view, with its own URL (shareable, Back closes it)
  function openNode(pk) {
    if (!pk) return;
    if (route.node === pk) return;
    history[route.node ? "replaceState" : "pushState"]({ node: true }, "", "#node=" + encodeURIComponent(pk));
    applyRoute();
  }
  function leaveNode() {
    if (!route.node) return;
    route.node = null;
    if (history.state && history.state.node) history.back();
    else {
      history.replaceState(null, "", hashFor(route.view, route.params));
      applied = location.hash;
      syncLanguage();
    }
  }
  function show(id, params = {}) {
    const key = JSON.stringify(params);
    route.view = id;
    route.params = { ...params };
    for (const b of tabs) {
      const selected = b.dataset.tab === id;
      b.setAttribute("aria-selected", selected);
      b.tabIndex = selected ? 0 : -1;
      $(`#tab-${b.dataset.tab}`).classList.toggle("active", selected);
    }
    if (drawn[id] !== key) {
      drawn[id] = key;
      VIEWS[id]();
    }
    if (id === "map" && LMAP) LMAP.invalidateSize();
    if (id === "planner" && PMAP) PMAP.invalidateSize();
    tabs.find((b) => b.dataset.tab === id)?.scrollIntoView({ block: "nearest", inline: "nearest" });
    syncLanguage();
  }
  // redraw a view on its next display (theme change, new data)
  const invalidate = (...ids) => ids.forEach((id) => delete drawn[id]);
  let applied = null;
  function applyRoute() {
    if (location.hash === applied) return;   // popstate and hashchange both report one navigation
    applied = location.hash;
    const r = parseHash();
    if (!r) return;
    if (r.node) {
      if (!drawn[route.view]) show(route.view, route.params);
      route.node = r.node;
      renderNode(r.node);
      syncLanguage();
      return;
    }
    route.node = null;
    closeNodePanel();
    show(r.view, r.params);
  }
  for (const b of tabs) {
    b.id = `nav-${b.dataset.tab}`;
    b.setAttribute("aria-controls", `tab-${b.dataset.tab}`);
    const panel = $(`#tab-${b.dataset.tab}`);
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", b.id);
  }
  tabs.forEach((b, i) => {
    b.addEventListener("click", () => { if (route.view !== b.dataset.tab || route.node) navigate(b.dataset.tab); });
    b.addEventListener("keydown", (e) => {
      const next = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i + tabs.length - 1) % tabs.length,
        Home: 0, End: tabs.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      tabs[next].focus();
      navigate(tabs[next].dataset.tab);
    });
  });
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-view]");
    if (!b) return;
    ev.preventDefault();
    navigate(b.dataset.view);
    $(`#nav-${b.dataset.view}`)?.focus();
  });
  addEventListener("popstate", applyRoute);
  addEventListener("hashchange", applyRoute);
