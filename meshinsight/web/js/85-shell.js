  // -------------------------------------------------------------------- header
  const themeBtn = $("#theme");
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    themeBtn.setAttribute("aria-pressed", theme === "dark");
    $('meta[name="theme-color"]').content = cssv("--slab");
    // maps take their marker and tile colours from the theme when drawn
    atlasRefresh();
    invalidate("map", "planner", "home", "repeaters");
    if (["map", "planner", "overview", "repeaters"].includes(route.view) && !route.node) show(route.view, route.params);
  }
  themeBtn.setAttribute("aria-pressed", isDark());
  $('meta[name="theme-color"]').content = cssv("--slab");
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
