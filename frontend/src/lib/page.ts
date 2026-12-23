// What render.py embeds in the page, read once at start: the report, the shell settings, the
// translations. Tests and a bare `vite` dev page get empty stand-ins. The live feed may swap in a
// newer report: REPORT is a live binding, and useReport() re-renders whoever reads it.
import { useSyncExternalStore } from "react";
import { setLanguage, type Lang } from "./i18n";
import { decode, unpack } from "./logic/pack.js";
import { indexReport, readJson, type Report, type Shell } from "./report";

type Packed = { "~": string[]; late?: boolean; view: unknown };

const EMPTY: Report = { meta: { generated: 0, window_h: 0, region: {} }, nodes: [], edges: [], observers: [] };
const lang = (["fr", "nl", "en"].includes(document.documentElement.lang) ? document.documentElement.lang : "en") as Lang;

// The page carries the report in two parts (render.py: split_view): what the first screens read, before the
// app, then every other section, still arriving when the app starts.
const embedded = readJson<Report | Packed>("report", EMPTY);
export let REPORT: Report = unpack(embedded);
export const SHELL: Shell = readJson("shell", {
  lang, brand: "BeMeshLink", region: "", links: [], languages: [], apiPage: "api.en.html",
  networkLink: { href: "#", label: "" }, generated: "—", generatedIso: "", window: "", sources: "", compute: "",
});
setLanguage(lang, readJson("translations", {}));
indexReport(REPORT);

export const HAS_AREAS = Object.keys(REPORT.areas || {}).length > 0;
/** The assistant's name when this server answers questions; without it nothing on the page mentions them. */
export const MERLE = SHELL.ask || "";
export const HAS_ASK = !!SHELL.ask;
/** Whether a request to the people who run the site can be sent here and answered. */
export const HAS_SUPPORT = !!SHELL.support;

/** Whether render.py painted the home before the app mounted: then nothing makes an entrance twice. */
export const FIRST_PAINT = !!document.querySelector("#root .first-paint");

const swapped = new Set<() => void>();
const redraw = () => { for (const fn of swapped) fn(); };
let version = 0;

/** Whether the sections after the app are in REPORT: still arriving, there, or lost with the connection. */
export type Sections = "loading" | "ready" | "failed";
let sections: Sections = "late" in embedded && embedded.late ? "loading" : "ready";

/** Swap in a newer snapshot (the live feed found one): index it, then redraw whoever reads it. */
export function swapReport(next: Report) {
  REPORT = next;
  indexReport(next);
  sections = "ready";   // a newer report is whole: the page's own late sections no longer matter
  version += 1;
  redraw();
}

/** The late sections join the same REPORT object, so an open view keeps what the reader was doing. */
function addSections() {
  if (sections !== "loading") return;
  try {
    const late = decode(JSON.parse(document.getElementById("report-late")!.textContent!), (embedded as Packed)["~"]) as Record<string, object>;
    for (const [name, section] of Object.entries(late)) REPORT[name] = name in REPORT ? Object.assign(REPORT[name] as object, section) : section;
    indexReport(REPORT);
    sections = "ready";
  } catch (error) {   // the page was cut short
    console.warn("report:", error);
    sections = "failed";
  }
  redraw();
}
if (sections === "loading") {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", addSections, { once: true });
  else addSections();
}

const subscribe = (fn: () => void) => { swapped.add(fn); return () => { swapped.delete(fn); }; };
/** The current report; the caller re-renders when a newer one arrives and when its late sections do. */
export const useReport = () => { useSyncExternalStore(subscribe, () => `${version}:${sections}`); return REPORT; };
/** How many times the report was swapped: a key that redraws a view from scratch. */
export const useReportVersion = () => useSyncExternalStore(subscribe, () => version);
/** Whether every section is in: a view that reads more than the first ones (render.py: FIRST_SECTIONS) waits for it. */
export const useSections = () => useSyncExternalStore(subscribe, () => sections);
