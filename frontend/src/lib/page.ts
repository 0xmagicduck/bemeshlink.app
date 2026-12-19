// What render.py embeds in the page, read once at start: the report, the shell settings, the
// translations. Tests and a bare `vite` dev page get empty stand-ins.
import { setLanguage, type Lang } from "./i18n";
import { indexReport, readJson, type Report, type Shell } from "./report";

const EMPTY: Report = { meta: { generated: 0, window_h: 0, region: {} }, nodes: [], edges: [], observers: [] };
const lang = (["fr", "nl", "en"].includes(document.documentElement.lang) ? document.documentElement.lang : "en") as Lang;

export const REPORT: Report = readJson("report", EMPTY);
export const SHELL: Shell = readJson("shell", {
  lang, brand: "BeMeshLink", region: "", links: [], languages: [], apiPage: "api.en.html",
  networkLink: { href: "#", label: "" }, generated: "—", generatedIso: "", window: "", sources: "", compute: "",
});
setLanguage(lang, readJson("translations", {}));
indexReport(REPORT);

export const HAS_AREAS = Object.keys(REPORT.areas || {}).length > 0;

/** Whether render.py painted the home before the app mounted: then nothing makes an entrance twice. */
export const FIRST_PAINT = !!document.querySelector("#root .first-paint");
