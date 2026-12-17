  // -------------------------------------------------------------------- header
  const themeBtn = $("#theme");
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    themeBtn.setAttribute("aria-pressed", theme === "dark");
    $('meta[name="theme-color"]').content = cssv("--paper");
    // maps take their marker and tile colours from the theme when drawn
    atlasRefresh();
    invalidate("map", "planner", "home", "repeaters");
    if (["map", "planner", "overview", "repeaters"].includes(route.view) && !route.node) show(route.view, route.params);
  }
  themeBtn.setAttribute("aria-pressed", isDark());
  $('meta[name="theme-color"]').content = cssv("--paper");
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
  }
  railToggle.addEventListener("click", () => applyRail(!shell.classList.contains("rail-collapsed")));
  if (prefs.get("rail") === "folded") applyRail(true);
