  // --------------------------------------------------------------- map helpers
  function shapeSvg(shape, col, ring, size = 16) {
    // status is carried by shape as well as colour (colour-blind safe), drawn in a 16 px box
    const c = 8;
    let m;
    if (shape === "diamond") m = `<rect x="3.5" y="3.5" width="9" height="9" transform="rotate(45 8 8)" fill="${col}" stroke="${cssv("--surface")}" stroke-width="1.5"/>`;
    else if (shape === "tri") m = `<path d="M2.5,4 L13.5,4 L8,13.5 Z" fill="${col}" stroke="${cssv("--surface")}" stroke-width="1.5"/>`;
    else if (shape === "cross") m = `<path d="M3.5,3.5 L12.5,12.5 M12.5,3.5 L3.5,12.5" stroke="${col}" stroke-width="3" stroke-linecap="round"/>`;
    else if (shape === "ring") m = `<circle cx="${c}" cy="${c}" r="4.5" fill="${cssv("--surface")}" stroke="${col}" stroke-width="2.2"/>`;
    else if (shape === "small") m = `<circle cx="${c}" cy="${c}" r="3" fill="${cssv("--surface")}" stroke="${col}" stroke-width="1.4"/>`;
    else m = `<circle cx="${c}" cy="${c}" r="5" fill="${col}" stroke="${cssv("--surface")}" stroke-width="1.5"/>`;
    const r = ring ? `<circle cx="${c}" cy="${c}" r="7.2" fill="none" stroke="${cssv("--ink")}" stroke-width="1.2"/>` : "";
    return `<svg width="${size}" height="${size}" viewBox="0 0 16 16" aria-hidden="true">${r}${m}</svg>`;
  }
  function terrainLayer(grid) {
    const [cols, rows] = grid.size;
    const image = document.createElement("canvas");
    image.width = cols;
    image.height = rows;
    const ctx = image.getContext("2d");
    const z = grid.elevation_m, min = Math.min(...z), max = Math.max(...z);
    for (let j = 0; j < rows; j++) {
      for (let i = 0; i < cols; i++) {
        const value = (z[j * cols + i] - min) / (max - min || 1);
        ctx.fillStyle = `hsl(${180 - value * 139} 65% ${36 + value * 34}%)`;
        ctx.fillRect(i, rows - j - 1, 1, 1);
      }
    }
    const [lat, lon] = grid.origin, [dy, dx] = grid.step;
    return L.imageOverlay(image.toDataURL(), [[lat, lon], [lat + (rows - 1) * dy, lon + (cols - 1) * dx]],
      { opacity: 0.62, interactive: false, alt: tr("Elevation data") });
  }
  function addTiles(map, host) {
    host.classList.toggle("dark", isDark());
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
  }
  // A Leaflet map inside a scrolling page: on touch screens one finger scrolls the page and two
  // fingers pan and zoom the map (a hint says so); the mouse wheel zooms once the map is clicked.
  function newMap(host, { hint = true, ...options } = {}) {
    const touch = matchMedia("(pointer: coarse)").matches;
    const map = L.map(host, { zoomSnap: 1, scrollWheelZoom: false, dragging: !touch, ...options });
    if (location.protocol === "file:") {
      const note = L.control({ position: "bottomleft" });
      note.onAdd = () => { const d = L.DomUtil.create("div", "mi-filenote"); d.textContent = tr("Background map hidden: OpenStreetMap tiles need the page served over http(s), e.g. python3 -m http.server -d site"); return d; };
      note.addTo(map);
    }
    map.on("click", () => map.scrollWheelZoom.enable());
    host.addEventListener("mouseleave", () => map.scrollWheelZoom.disable());
    if (touch && hint) {
      const tipBox = document.createElement("div");
      tipBox.className = "map-hint";
      tipBox.setAttribute("aria-hidden", "true");
      tipBox.textContent = tr("Use two fingers to move the map");
      host.appendChild(tipBox);
      let timer;
      host.addEventListener("touchmove", (ev) => {
        if (ev.touches.length !== 1) { tipBox.classList.remove("show"); return; }
        tipBox.classList.add("show");
        clearTimeout(timer);
        timer = setTimeout(() => tipBox.classList.remove("show"), 1400);
      }, { passive: true });
    }
    return map;
  }
