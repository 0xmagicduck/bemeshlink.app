(() => {
  "use strict";
  const areas = JSON.parse(document.getElementById("areas").textContent);
  const map = L.map("map", { attributionControl: false, scrollWheelZoom: false });
  const colors = { "be-vlg": "#368480", "be-wal": "#527c9d", "be-bru": "#ad6b35" };
  const boundaries = L.geoJSON(areas, {
    style: (area) => ({ color: "#fff", weight: 1.4, fillColor: colors[area.properties.group], fillOpacity: 0.73 }),
    onEachFeature(area, layer) {
      const link = document.getElementById(area.id);
      if (!link) return;
      layer.bindTooltip(link.querySelector("strong").textContent, { sticky: true });
      layer.on("click", () => { window.location.assign(link.href); });
      const highlight = () => layer.setStyle({ fillOpacity: 1 });
      const clear = () => layer.setStyle({ fillOpacity: 0.73 });
      layer.on("mouseover", () => { link.classList.add("is-highlighted"); highlight(); });
      layer.on("mouseout", () => { link.classList.remove("is-highlighted"); clear(); });
      link.addEventListener("focus", highlight);
      link.addEventListener("blur", clear);
      link.addEventListener("mouseenter", highlight);
      link.addEventListener("mouseleave", clear);
    },
  }).addTo(map);
  const fit = () => map.fitBounds(boundaries.getBounds(), { padding: [16, 16] });
  fit();
  map.on("resize", fit);
})();
