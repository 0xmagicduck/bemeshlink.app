  // ------------------------------------------------------------------ map view
  // The atlas with its layer switches (22-atlas.js), the reach check and, in Expert, the repeaters
  // whose failure would cut part of the mesh off.
  function mapView() {
    reachPanel();
    if (route.params.reach === "1") requestAnimationFrame(() => { $("#reach-card").scrollIntoView({ block: "nearest" }); $("#reach-locate").focus({ preventScroll: true }); });
    const imp = Object.entries(D.resilience.impact).sort((a, b) => b[1].length - a[1].length);
    $("#cuts").innerHTML = imp.length ? imp.map(([a, cut]) => {
      const names = cut.slice(0, 10).map(nameOf).join(", ") + (cut.length > 10 ? "…" : "");
      return `<li class="finding is-warning"><button type="button" class="nlink" data-pk="${esc(a)}">${glyph(NODES.get(a)?.status || "up", 11)}${esc(nameOf(a))}</button>
        <p><data value="${cut.length}">${fmt(cut.length, 0)}</data> ${esc(tr`nodes cut off if it fails: ${names}`)}</p></li>`;
    }).join("") : `<li class="finding is-good">${esc(tr("No single point of failure among live regional repeaters."))}</li>`;
    $("#cuts").onclick = (ev) => {
      const button = ev.target.closest("button[data-pk]");
      if (button) openNode(button.dataset.pk);
    };
  }
