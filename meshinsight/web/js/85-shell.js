  // -------------------------------------------------------------------- header
  const themeBtn = $("#theme");
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    themeBtn.setAttribute("aria-pressed", theme === "dark");
    $('meta[name="theme-color"]').content = cssv("--chrome");
    // maps take their marker and tile colours from the theme when drawn
    invalidate("map", "planner", "home");
    if (["map", "planner", "overview"].includes(route.view) && !route.node) show(route.view, route.params);
  }
  themeBtn.setAttribute("aria-pressed", isDark());
  $('meta[name="theme-color"]').content = cssv("--chrome");
  themeBtn.addEventListener("click", () => {
    const theme = isDark() ? "light" : "dark";
    prefs.set("theme", theme);
    applyTheme(theme);
  });
  const menuButton = $("#menu-button"), menuList = $("#menu-list");
  function closeMenu() {
    menuList.hidden = true;
    menuButton.setAttribute("aria-expanded", "false");
  }
  menuButton.addEventListener("click", () => {
    const open = menuList.hidden;
    menuList.hidden = !open;
    menuButton.setAttribute("aria-expanded", String(open));
    if (open) menuList.querySelector("a, button:not([hidden])")?.focus();
  });
  menuList.addEventListener("click", (ev) => {
    const item = ev.target.closest("a, button");
    if (!item) return;
    if (item.dataset.action === "search") openSearch();
    if (item.tagName === "A" || item.dataset.action) closeMenu();
  });
  document.addEventListener("click", (ev) => { if (!menuList.hidden && !ev.target.closest(".menu")) closeMenu(); });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !menuList.hidden) { closeMenu(); menuButton.focus(); }
  });
  // Simple / Expert switch
  for (const b of document.querySelectorAll(".mode-switch button")) {
    b.setAttribute("aria-pressed", b.dataset.mode === mode);
    b.addEventListener("click", () => switchMode(b.dataset.mode));
  }
  // the beacon of the selected view slides from one view to the next
  const railMark = $(".rail-indicator");
  function placeRailMark() {
    const tab = document.querySelector('nav.tabs button[aria-selected="true"]');
    if (!railMark) return;
    if (!tab || !tab.offsetParent) { railMark.classList.remove("ready"); return; }
    const first = !railMark.classList.contains("ready");
    if (first) railMark.style.transition = "none";
    if (railLayout.matches) {
      const h = Math.round(tab.offsetHeight * 0.46);
      railMark.style.width = "3px";
      railMark.style.height = h + "px";
      railMark.style.transform = `translate(0, ${tab.offsetTop + (tab.offsetHeight - h) / 2}px)`;
    } else {
      const w = Math.min(28, Math.round(tab.offsetWidth * 0.5));
      railMark.style.width = w + "px";
      railMark.style.height = "3px";
      railMark.style.transform = `translate(${tab.offsetLeft + (tab.offsetWidth - w) / 2}px, ${tab.offsetTop + tab.offsetHeight - 4}px)`;
    }
    if (first) { void railMark.offsetWidth; railMark.style.transition = ""; }
    railMark.classList.add("ready");
  }
  new MutationObserver(placeRailMark).observe($("nav.tabs"), { subtree: true, attributes: true, attributeFilter: ["aria-selected"] });
  railLayout.addEventListener?.("change", placeRailMark);
  addEventListener("resize", placeRailMark);
  document.fonts?.ready.then(placeRailMark);
  // folding the rail (desktop): icons only, the labels survive as tooltips and accessible
  // names, and the choice is kept between visits
  const shell = $(".dashboard-shell"), railToggle = $("#rail-toggle");
  function applyRail(collapsed) {
    shell.classList.toggle("rail-collapsed", collapsed);
    prefs.set("rail", collapsed ? "folded" : "open");
    railToggle.setAttribute("aria-expanded", String(!collapsed));
    const label = collapsed ? tr("Expand menu") : tr("Collapse menu");
    railToggle.setAttribute("aria-label", label);
    railToggle.title = label;
    for (const b of document.querySelectorAll("nav.tabs button")) {
      if (collapsed) b.title = b.textContent.trim();
      else b.removeAttribute("title");
    }
    const link = $(".regional-link");
    if (link) {
      if (collapsed) link.title = link.textContent.trim();
      else link.removeAttribute("title");
    }
    placeRailMark();
  }
  railToggle.addEventListener("click", () => applyRail(!shell.classList.contains("rail-collapsed")));
  if (prefs.get("rail") === "folded") applyRail(true);
