(() => {
  "use strict";
  const areas = JSON.parse(document.getElementById("areas").textContent);
  const map = L.map("map", { attributionControl: false, scrollWheelZoom: false, zoomSnap: 0.25 });
  const palette = getComputedStyle(document.querySelector(".directory"));
  const toneOf = (group) => palette.getPropertyValue(`--${group}`).trim();
  const boundaries = L.geoJSON(areas, {
    style: (area) => {
      const tone = toneOf(area.properties.group);
      return { color: tone, weight: 1.5, fillColor: tone, fillOpacity: 0.23 };
    },
    onEachFeature(area, layer) {
      const link = document.getElementById(area.id);
      if (!link) return;
      layer.bindTooltip(link.querySelector("strong").textContent, { sticky: true });
      layer.on("click", () => { window.location.assign(link.href); });
      const highlight = () => layer.setStyle({ color: toneOf("be-bru"), fillOpacity: 0.65 });
      const clear = () => boundaries.resetStyle(layer);
      layer.on("mouseover", () => { link.classList.add("is-highlighted"); highlight(); });
      layer.on("mouseout", () => { link.classList.remove("is-highlighted"); clear(); });
      link.addEventListener("focus", highlight);
      link.addEventListener("blur", clear);
      link.addEventListener("mouseenter", highlight);
      link.addEventListener("mouseleave", clear);
    },
  }).addTo(map);
  for (const [group, position] of Object.entries({ "be-vlg": [51.12, 4.12], "be-bru": [50.86, 4.35], "be-wal": [50.33, 5.12] })) {
    const label = document.createElement("span");
    label.textContent = document.querySelector(`#${group} strong`).textContent;
    L.tooltip({ className: "map-label", direction: "top", offset: [0, -6], opacity: 1 })
      .setLatLng(position).setContent(label).addTo(map);
  }
  const fit = () => map.fitBounds(boundaries.getBounds(), { padding: [16, 16] });
  fit();
  map.on("resize", fit);
})();
