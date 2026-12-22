(function () {
  const root = document.documentElement;
  const options = document.currentScript.dataset;
  let theme, mode;
  try {
    theme = localStorage.getItem("mi-theme");
    if ("dashboard" in options) mode = localStorage.getItem("mi-mode");
  } catch (error) { /* storage may be disabled */ }
  const light = theme === "light" || (!theme && "system" in options && matchMedia("(prefers-color-scheme: light)").matches);
  root.dataset.theme = light ? "light" : "dark";
  if ("dashboard" in options) {
    root.dataset.mode = mode === "expert" ? "expert" : "simple";
    // another view or a repeater: the home's first paint would flash the wrong page (design/tokens.css)
    if (!/^(#(overview|home|content|support\b.*)?(\?.*)?)?$/.test(location.hash)) root.dataset.deep = "";
  }
  const meta = document.querySelector('meta[name="theme-color"]');
  if (light && meta && !meta.hasAttribute("data-fixed")) meta.content = "#e3e7e9";
})();
