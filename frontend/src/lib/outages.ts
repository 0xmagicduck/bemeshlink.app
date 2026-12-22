// Outages as every page tells them: which repeaters count (the followed ones, as /statut does), since when,
// and the words for a cause and for what to check (the same ones as meshinsight/pages.py).
import { fmt, pct } from "./format";
import { language, tr } from "./i18n";
import { placeName, type ActionCode, type AreaHeat, type Incident, type Report } from "./report";
import type { Repeater } from "./relays";

export const followed = (n: Partial<Repeater> | undefined) => !!n?.region && n.status !== "retired" && n.measurable !== false;
/** Silent since: the last sign of life, else when the outage was declared. */
export const silentSince = (n: Repeater) => Number(n.silent_since ?? n.outage_start);
/** The followed repeaters whose outage is declared, the latest to go silent first (render.py paints the same ones). */
export const followedOut = (report: Report) => (report.nodes as Repeater[]).filter((n) => followed(n) && n.outage_start != null)
  .sort((a, b) => silentSince(b) - silentSince(a) || (a.pk < b.pk ? -1 : 1));

export const areaOf = (report: Report, code: string | null | undefined) =>
  code && report.areas?.[code] ? placeName(report.areas[code] as Record<string, unknown>) : "";
/** The provinces and Brussels: the areas no other one belongs to. */
export function provinces(report: Report) {
  const areas = (report.areas || {}) as Record<string, { parent?: string }>;
  const parents = new Set(Object.values(areas).map((a) => a.parent));
  return Object.keys(areas).filter((code) => code.includes("-") && !parents.has(code));
}
/** Relays of a province over its last three whole hours against the same hours before; null when that says nothing. */
export function trafficOf(report: Report, code: string) {
  const h = (report.traffic as { heat?: Record<string, AreaHeat> } | undefined)?.heat?.[code];
  if (!h || h.few) return null;
  const last = h.relays.map((v, i) => [v, h.usual[i], h.seen[i]] as const).filter(([v]) => v !== null).slice(-3);
  const usual = last.reduce((s, [, u]) => s + (u ?? 0), 0);
  if (last.length < 3 || usual < 30 || last.some(([, u, seen]) => u === null || seen < 0.5)) return null;
  return last.reduce((s, [v]) => s + v!, 0) / usual;
}

export function causeText({ code, evidence: e = {} }: Incident["cause"]) {
  const n = Number(e.n), of = Number(e.of), days = Number(e.days);
  switch (code) {
    case "observer": return tr("The observer that heard it went silent at the same moment: the repeater may still be working.");
    case "radio_settings": return tr("It reports another radio setting than the network's.");
    case "restart": return tr("It came back with its clock reset: it restarted.");
    case "neighbours": return of === 1 ? tr("Its only known neighbour was silent at the same moment: it may only be out of earshot.")
      : tr`${n} of its ${of} known neighbours were silent at the same moment: it may only be out of earshot.`;
    case "reboots": return tr`It restarted ${n} times in ${days} days.`;
    case "night": return tr`It often goes silent in the evening and returns in the morning (${Number(e.nights)} nights in 30 days): a weak battery, or little traffic at night.`;
    case "busy": return tr`It was transmitting at least ${pct(Number(e.duty_1h))} of the time just before.`;
    case "flapping": return tr`It had ${n} outages in ${days} days.`;
    default: return tr("Cause unknown. That is the usual case: nothing else was seen to change at that moment.");
  }
}
export const checkText = (action: ActionCode) => ({
  check_observer: tr("Check the observer's power and connection first."),
  check_radio: tr("Compare its frequency and radio profile with the network's."),
  check_power: tr("Check its power supply, then set its clock."),
  check_neighbours: tr("Look at its neighbours first."),
  check_battery: tr("Check the battery, and the solar panel if it has one."),
  lower_traffic: tr("Limit what it relays: set flood.max.unscoped 4, and a region scope."),
  check_power_antenna: tr("Check its power and antenna, then restart it."),
})[action] ?? "";

/** The pages to share (meshinsight/pages.py), in the page's language. */
export const sharePage = (pk: string) => ({ fr: "/relais/", nl: "/repeater/", en: "/relay/" })[language()] + pk;
export const statusPage = () => ({ fr: "/statut", nl: "/toestand", en: "/status" })[language()];

/** How many are out, and how many of them are news. */
export function outLine(report: Report) {
  const out = followedOut(report), fresh = out.filter((n) => report.meta.generated - silentSince(n) < 86400).length;
  return !out.length ? tr("None is out.") : out.length === 1 ? tr("One is out.")
    : fresh ? tr`${out.length} are out, ${fresh} of them for less than a day.` : tr`${out.length} are out.`;
}

/** Why the light has its colour, beyond the count of repeaters: one sentence each. */
export function sentence(report: Report) {
  const s = report.summary;
  if (!s) return "";
  const reasons = (s.reasons || []) as string[];
  const total = (s.repeaters_followed ?? s.repeaters_in_service) as number, up = (s.repeaters_followed_up ?? s.repeaters_up) as number;
  const doubt = total - up - followedOut(report).length;   // so that the three add up
  return [
    tr`${fmt(up, 0)} of ${fmt(total, 0)} followed repeaters are up.`,
    outLine(report),
    doubt > 0 && (doubt === 1 ? tr("One is uncertain.") : tr`${doubt} are uncertain.`),
    reasons.includes("traffic_low") && tr`Relayed traffic is at ${pct(s.flow_ratio as number)} of its usual level.`,
    reasons.includes("low_score") && tr("The health score is unusually low."),
  ].filter(Boolean).join(" ");
}
