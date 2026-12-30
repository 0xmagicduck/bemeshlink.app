/* Reading any moment across every service (pointer, finger, arrow keys), and the refresh after each round. */
"use strict";

function travel(box) {
  const { labels, cells, names, states } = JSON.parse(box.querySelector("script").textContent);
  const plot = box.querySelector(".plot"), input = box.querySelector("input"), cursor = box.querySelector(".cursor");
  const when = box.querySelector(".when"), back = box.querySelector(".back"), strip = box.querySelector(".strip");
  const figures = [...box.querySelectorAll(".plot .figure")], marks = [...box.querySelectorAll(".plot .mark")];
  const rest = figures.map((figure, n) => [figure.textContent, marks[n].className]);
  const kinds = ["ok", "degraded", "down", "unknown"], last = labels.length - 1;

  function show(at) {           // null: back to the present
    const past = at !== null;
    box.toggleAttribute("data-past", past);
    cursor.hidden = back.hidden = !past;
    when.classList.toggle("is-past", past);
    when.textContent = past ? labels[at] : when.dataset.now;
    figures.forEach((figure, n) => {
      figure.textContent = past ? cells[n][at][1] : rest[n][0];
      marks[n].className = past ? `mark is-${kinds[cells[n][at][0]]}` : rest[n][1];
    });
    input.value = past ? at : last;
    const bad = names.filter((_, n) => [1, 2].includes(cells[n][input.value][0])).map((name) => {
      const [state, text] = cells[names.indexOf(name)][input.value];
      return `${name} ${states[state]}, ${text}`;
    });
    input.setAttribute("aria-valuetext", [labels[input.value], ...bad].join(". "));
    if (past) {
      const area = strip.getBoundingClientRect(), left = plot.getBoundingClientRect().left;
      cursor.style.setProperty("--at", `${area.left - left + area.width * (at + 0.5) / labels.length}px`);
    }
  }
  function pointed(event) {
    const area = strip.getBoundingClientRect(), part = (event.clientX - area.left) / area.width;
    if (part >= 0 && part <= 1) show(Math.min(last, Math.floor(part * labels.length)));
    else if (event.pointerType === "mouse") show(null);
  }
  input.hidden = false;
  show(null);
  new ResizeObserver(() => { if (!cursor.hidden) show(Number(input.value)); }).observe(plot);
  plot.addEventListener("pointermove", pointed);
  plot.addEventListener("pointerdown", pointed);
  plot.addEventListener("pointerleave", (event) => { if (event.pointerType === "mouse") show(null); });
  plot.addEventListener("pointercancel", () => show(null));      // the finger was scrolling the page
  input.addEventListener("input", () => show(Number(input.value)));
  input.addEventListener("keydown", (event) => { if (event.key === "Escape") show(null); });
  back.addEventListener("click", () => { show(null); input.focus({ preventScroll: true }); });
}

let loaded = performance.now();
function age() {
  const fresh = document.querySelector(".fresh");
  if (!fresh) return;
  const seconds = Math.round(Number(fresh.dataset.age) + (performance.now() - loaded) / 1000);
  const stale = seconds > Number(fresh.dataset.limit) && !document.querySelector("[data-past]");      // reading the past pauses the refresh
  fresh.classList.toggle("is-stale", stale);
  if (Number(fresh.dataset.age) >= 3600) return;      // the server's words, in hours or days
  fresh.textContent = (stale ? fresh.dataset.stale : fresh.dataset.measured)
    .replace("{age}", seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min`);
}

let asking = false;
async function refresh() {
  // not while someone reads the past, nor behind another tab
  if (asking || document.hidden || document.querySelector("[data-past]")) return;
  asking = true;
  try {
    const response = await fetch(location.pathname, { cache: "no-store", signal: AbortSignal.timeout(10000) });
    if (!response.ok) return;
    const next = new DOMParser().parseFromString(await response.text(), "text/html");
    const main = document.getElementById("content"), fresh = next.getElementById("content");
    if (!fresh || document.querySelector("[data-past]")) return;
    const measured = (root) => root.querySelector(".slab").dataset.measure;
    if (measured(main) === measured(fresh) && document.title === next.title) return;       // the title says when the rounds have stopped
    const focused = document.activeElement?.closest(".strips")?.id;
    fresh.querySelector("#last-day").classList.add("is-new");
    main.replaceChildren(...fresh.childNodes);
    if (document.title !== next.title) document.querySelector("[role=status]").textContent = document.querySelector("h1").textContent;
    document.title = next.title;
    loaded = performance.now();
    document.querySelectorAll(".strips").forEach(travel);
    if (focused) document.querySelector(`#${focused} input`).focus({ preventScroll: true });
    age();
  } catch { /* offline or restarting: the age shown keeps growing, and says so after three minutes */ } finally {
    asking = false;
  }
}

document.querySelectorAll(".strips").forEach(travel);
age();
setInterval(age, 1000);
setInterval(refresh, 15000);
document.addEventListener("visibilitychange", refresh);
