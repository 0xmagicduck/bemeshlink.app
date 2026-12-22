// What render.py embeds in the page, read once at start: the report, the shell settings, the
// translations. Tests and a bare `vite` dev page get empty stand-ins. The live feed may swap in a
// newer report: REPORT is a live binding, and useReport() re-renders whoever reads it.
import { useSyncExternalStore } from "react";
import { setLanguage, type Lang } from "./i18n";
import { indexReport, readJson, type Report, type Shell } from "./report";

const EMPTY: Report = { meta: { generated: 0, window_h: 0, region: {} }, nodes: [], edges: [], observers: [] };
const lang = (["fr", "nl", "en"].includes(document.documentElement.lang) ? document.documentElement.lang : "en") as Lang;

export let REPORT: Report = readJson("report", EMPTY);
export const SHELL: Shell = readJson("shell", {
  lang, brand: "BeMeshLink", region: "", links: [], languages: [], apiPage: "api.en.html",
  networkLink: { href: "#", label: "" }, generated: "—", generatedIso: "", window: "", sources: "", compute: "",
});
setLanguage(lang, readJson("translations", {}));
indexReport(REPORT);

export const HAS_AREAS = Object.keys(REPORT.areas || {}).length > 0;
/** Whether this server answers questions (assistant.enabled): without it nothing on the page mentions them. */
export const HAS_ASK = !!SHELL.ask;

/** Whether render.py painted the home before the app mounted: then nothing makes an entrance twice. */
export const FIRST_PAINT = !!document.querySelector("#root .first-paint");

const swapped = new Set<() => void>();
let version = 0;

/** Swap in a newer snapshot (the live feed found one): index it, then redraw whoever reads it. */
export function swapReport(next: Report) {
  REPORT = next;
  indexReport(next);
  version += 1;
  for (const fn of swapped) fn();
}

const subscribe = (fn: () => void) => { swapped.add(fn); return () => { swapped.delete(fn); }; };
/** The current report; the caller re-renders when a newer one arrives. */
export const useReport = () => { useSyncExternalStore(subscribe, () => version); return REPORT; };
/** How many times the report was swapped: a key that redraws a view from scratch. */
export const useReportVersion = () => useSyncExternalStore(subscribe, () => version);
