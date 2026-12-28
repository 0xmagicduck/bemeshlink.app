/* The report of an owner's description (pages.py, repeaters.py): the server hides it at once, so does the page. */
(function () {
  "use strict";
  const said = document.getElementById("rl-described"), form = said.querySelector("form"), state = document.getElementById("rl-reported");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    let status = 0;
    try {
      status = (await fetch(form.dataset.to, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text: document.getElementById("rl-wrong").value, lang: document.documentElement.lang})})).status;
    } catch (error) { /* offline: said below */ }
    if (status === 404) return location.reload();       // taken away since the page was opened
    if (status === 200) said.remove(); else button.disabled = false;
    state.dataset.kind = status === 200 ? "done" : "error";
    state.textContent = state.dataset[status === 200 ? "sent" : status === 409 ? "checked" : "unsent"];
    state.focus();      // the button that had it may be gone
  });
  const scan = document.getElementById("rl-scan");      // its 3D model (model.js); a browser that cannot draw it keeps the words
  if (scan) MODEL.viewer(scan.querySelector("canvas"), scan.dataset.model).then((view) => {
    for (const button of scan.querySelectorAll("button")) button.addEventListener("click", () => view.zoom(+button.dataset.zoom));
  }).catch(() => scan.remove());
})();
