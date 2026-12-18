  // -------------------------------------------------------------------- router
  // URLs: #view?key=value… (filters, sort, layers) · #node=<public key> (detail over the current
  // view). Old anchors (#overview, #repeaters, #signal, #method) keep working.
  // Two modes share the URLs: Simple (default) shows plain-language panels, Expert every model.
  // A view that only exists in Expert switches to it, with a notice and a way back.
  const VIEWS = {
    home, overview, repeaters, map: mapView, join: joinView, help: helpView,
    radio: () => { radioView(); signalView(); }, planner: plannerView, wardrive: wardriveView, traffic: trafficView,
    validation: assuranceView, observers: observersView, quality: qualityView, packets: packetsView, regions: regionsView,
  };
  const PANELS = { overview: { simple: "home", expert: "overview" } };
  // what a panel stands on: "map" floats its instruments over the atlas, "dock" lays a paper sheet
  // beside it, "sheet" covers it (the atlas then stops drawing)
  const SURFACE = { home: "map", map: "map" };
  const surfaceOf = (panel) => SURFACE[panel] || (panel === "repeaters" && mode === "simple" ? "dock" : "sheet");
  const ALIASES = { signal: "radio", method: "help", home: "overview", relays: "repeaters" };
  const EXPERT_ONLY = new Set(["validation", "packets", "traffic", "radio", "planner", "observers", "quality"]);
  // per-area scores exist only on a Belgian instance with areas below it
  const AREAS = Object.keys(D.areas || {}).length > 0;
  if (!AREAS) document.querySelectorAll('nav.tabs [data-tab="regions"]').forEach((b) => b.remove());
  const ROUTES = new Set(["overview", "repeaters", "map", "join", "help", "wardrive", ...EXPERT_ONLY, ...(AREAS ? ["regions"] : [])]);
  const MODE_AWARE = new Set(["map", "repeaters"]);   // one panel, drawn differently per mode
  const route = { view: "overview", params: {}, node: null };
  const drawn = {};          // panel -> what it was drawn with
  const allTabs = [...document.querySelectorAll("nav.tabs button")];
  const tabList = $("nav.tabs");
  const railLayout = matchMedia("(min-width: 1024px)");
  const updateTabOrientation = () => tabList.setAttribute("aria-orientation", railLayout.matches ? "vertical" : "horizontal");
  railLayout.addEventListener?.("change", updateTabOrientation);
  updateTabOrientation();
  let mode = document.documentElement.dataset.mode === "expert" ? "expert" : "simple";
  const visibleTabs = () => allTabs.filter((b) => b.dataset.for === mode);
  const panelOf = (view, m = mode) => (PANELS[view] && PANELS[view][m]) || view;
  function parseHash(hash = location.hash) {
    const raw = decodeURIComponent(hash.replace(/^#/, ""));
    if (raw === "content") return null;                       // skip link: stay where we are
    if (raw.startsWith("node=")) return { node: raw.slice(5) };
    const [path, query = ""] = raw.split("?");
    const view = ALIASES[path] || path;
    return { view: ROUTES.has(view) ? view : "overview", params: Object.fromEntries(new URLSearchParams(query)), anchor: path === "method" ? "method" : null };
  }
  function hashFor(view, params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v !== null && v !== undefined));
    return "#" + view + (q.toString() ? "?" + q : "");
  }
  function syncLanguage() {
    for (const language of document.querySelectorAll("#language, .menu-language")) language.hash = location.hash.replace(/^#/, "");
  }
  // keep a view's own state (filters, sort, layers) in the URL without a new history entry
  function setParams(patch) {
    for (const [k, v] of Object.entries(patch)) {
      if (v === "" || v === null || v === undefined || v === false) delete route.params[k];
      else route.params[k] = String(v);
    }
    drawn[panelOf(route.view)] = drawKey(route.view, route.params);
    if (!route.node) {
      history.replaceState(history.state, "", hashFor(route.view, route.params));
      applied = location.hash;
    }
    syncLanguage();
  }
  function navigate(view, params = {}, replace = false) {
    if (view !== route.view) { window.scrollTo(0, 0); $("#workspace").scrollTop = 0; }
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
  const drawKey = (view, params) => JSON.stringify(params) + (MODE_AWARE.has(view) ? mode : "");
  function show(id, params = {}) {
    if (EXPERT_ONLY.has(id) && mode === "simple") setMode("expert", true);
    route.view = id;
    route.params = { ...params };
    const panel = panelOf(id);
    for (const b of allTabs) {
      const selected = b.dataset.for === mode && b.dataset.tab === id;
      b.setAttribute("aria-selected", selected);
      b.tabIndex = selected ? 0 : -1;
    }
    const entering = !$(`#tab-${panel}`).classList.contains("active");
    const surface = surfaceOf(panel);
    $(".dashboard-shell").dataset.surface = surface;
    $(".dashboard-shell").dataset.panel = panel;
    if (entering) $("#workspace").scrollTop = 0;
    for (const p of document.querySelectorAll("main > .panel")) p.classList.toggle("active", p.id === `tab-${panel}`);
    const activeTab = visibleTabs().find((b) => b.dataset.tab === id);
    const viewLabel = (activeTab || allTabs.find((b) => b.dataset.tab === id))?.textContent.trim();
    $("#view-title").textContent = panel === "home" ? tr("Network status") : viewLabel;
    $(`#tab-${panel}`).setAttribute("aria-labelledby", activeTab?.id || "view-title");
    const key = drawKey(id, params);
    if (drawn[panel] !== key) {
      drawn[panel] = key;
      VIEWS[panel]();
    }
    if (surface === "sheet") atlasHide();
    else atlasShow(panel);
    if (id === "planner" && PMAP) PMAP.invalidateSize();
    activeTab?.scrollIntoView({ block: "nearest", inline: "nearest" });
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
      if (!drawn[panelOf(route.view)]) show(route.view, route.params);
      route.node = r.node;
      renderNode(r.node);
      syncLanguage();
      return;
    }
    route.node = null;
    closeNodePanel();
    show(r.view, r.params);
    if (r.anchor) $(`#${r.anchor}`)?.scrollIntoView();
  }
  // ------------------------------------------------------------------- modes
  const toast = $("#toast");
  let toastTimer = null;
  function notice(text, action, onAction) {
    $("#toast-text").textContent = text;
    const button = $("#toast-action");
    button.hidden = !action;
    button.textContent = action || "";
    button.onclick = () => { hideNotice(); onAction(); };
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(hideNotice, 9000);
  }
  function hideNotice() { toast.hidden = true; clearTimeout(toastTimer); }
  $("#toast-close").addEventListener("click", hideNotice);
  function setMode(next, automatic = false) {
    if (next === mode) return;
    mode = next;
    document.documentElement.dataset.mode = mode;
    prefs.set("mode", mode);
    for (const b of document.querySelectorAll(".mode-switch button")) b.setAttribute("aria-pressed", b.dataset.mode === mode);
    if (automatic) notice(tr("This view is part of Expert mode, now switched on."), tr("Back to Simple mode"), () => { setMode("simple"); navigate("overview"); });
    else hideNotice();
  }
  function switchMode(next) {
    if (next === mode) return;
    setMode(next);
    const view = EXPERT_ONLY.has(route.view) && mode === "simple" ? "overview" : route.view;
    if (route.node) leaveNode();
    if (view !== route.view) navigate(view, {}, true);
    else show(view, route.params);
  }
  for (const b of allTabs) {
    b.id = `nav-${b.dataset.for}-${b.dataset.tab}`;
    b.setAttribute("aria-controls", `tab-${panelOf(b.dataset.tab, b.dataset.for)}`);
  }
  for (const p of document.querySelectorAll("main > .panel")) p.setAttribute("role", "tabpanel");
  for (const b of allTabs) {
    b.addEventListener("click", () => { if (route.view !== b.dataset.tab || route.node) navigate(b.dataset.tab); });
    b.addEventListener("keydown", (e) => {
      const tabs = visibleTabs(), i = tabs.indexOf(b);
      const next = { [railLayout.matches ? "ArrowDown" : "ArrowRight"]: (i + 1) % tabs.length,
        [railLayout.matches ? "ArrowUp" : "ArrowLeft"]: (i + tabs.length - 1) % tabs.length,
        Home: 0, End: tabs.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      tabs[next].focus();
      navigate(tabs[next].dataset.tab);
    });
  }
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-view]");
    if (b) {
      ev.preventDefault();
      navigate(b.dataset.view);
      $(`#nav-${mode}-${b.dataset.view}`)?.focus();
      return;
    }
    const go = ev.target.closest("[data-mode-go]");
    if (go) switchMode(go.dataset.modeGo);
  });
  addEventListener("popstate", applyRoute);
  addEventListener("hashchange", applyRoute);
