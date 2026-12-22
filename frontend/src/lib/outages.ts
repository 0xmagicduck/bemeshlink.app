// Outages as every page tells them: which repeaters count (the followed ones, as /statut does), since when,
// and the words for a cause and for what to check (the same ones as meshinsight/pages.py).
import { fmt, pct } from "./format";
import { language, locale, tr } from "./i18n";
import { nodeOf, type ActionCode, type AreaHeat, type Incident, type Report, type Status } from "./report";
import { areaName, byImportance, inArea, isFollowed, outOf, type Repeater } from "./relays";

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

/** Provinces whose messages do not reach others: under one in ten heard there, of 50 or more sent without a scope.
 *  The one with the most closed ways first. */
export function stuckPairs(report: Report): { from: string; to: string[] }[] {
  const by = new Map<string, string[]>();
  for (const { from, to, text } of report.area_reach?.pairs ?? []) {
    const c = text.unscoped;
    if (from !== to && c && c.sent >= 50 && c.share !== null && c.share < 0.1) by.set(from, [...(by.get(from) ?? []), to]);
  }
  return [...by].map(([from, to]) => ({ from, to })).sort((a, b) => b.to.length - a.to.length || (a.from < b.from ? -1 : 1));
}
export const stuckLine = (report: Report, { from, to }: { from: string; to: string[] }) =>
  tr`Almost no message gets through from ${areaName(from, report.areas)} to ${new Intl.ListFormat(locale(), { type: "conjunction" }).format(to.map((c) => areaName(c, report.areas)))}.`;

/** The outages the Incidents page lists for a province ("" for the country): the followed ones under way and those ended in
 *  7 days; null when the report lists only the main ones. */
export function weekOutages(report: Report, area: string) {
  const s = report.incidents;
  if (!s || s.counts.listed < s.counts.open + s.counts.closed_7d) return null;
  return s.items.filter((i) => (i.end !== null || isFollowed(nodeOf(i.pk) as Repeater | undefined)) && (!area || inArea(i, area, report.areas))).length;
}

/** The pages to share (meshinsight/pages.py), in the page's language. */
export const sharePage = (pk: string) => ({ fr: "/relais/", nl: "/repeater/", en: "/relay/" })[language()] + pk;
export const statusPage = () => ({ fr: "/statut", nl: "/toestand", en: "/status" })[language()];

/** The important repeaters that are down (summary.py: important_out): what a verdict says before anything good. */
export function importantOut(report: Report) {
  const named = new Set((report.summary?.problems ?? []).filter((p) => p.kind === "repeaters_down").flatMap((p) => p.nodes ?? []));
  return byImportance(outOf(report.nodes).filter((n) => named.has(n.pk)));
}
/** The level as the pages say it: "partly" when all is well but for important repeaters that are down (summary.py: verdict). */
export const verdict = (report: Report) => (report.summary?.level === "ok" && importantOut(report).length ? "partly" : report.summary?.level ?? "warn");
export const VERDICTS: Record<string, [() => string, Status]> = {
  ok: [() => tr("The network is working well"), "up"],
  partly: [() => tr("The network is working, except in places"), "uncertain"],
  warn: [() => tr("The network is working, with some problems"), "uncertain"],
  bad: [() => tr("The network is badly disrupted"), "down"],
};
/** The most serious problem in a sentence, "" when no important repeater is down. */
export const worstLine = (report: Report) => {
  const n = importantOut(report).length;
  return !n ? "" : n === 1 ? tr("One important repeater is down.") : tr`${n} important repeaters are down.`;
};

/** How many are down, and how many of them the model is not sure of. */
export function outLine(report: Report) {
  const out = outOf(report.nodes), likely = out.filter((n) => n.status !== "down").length;
  return !out.length ? tr("None is down.") : out.length === 1 ? tr("One is down.")
    : likely === 1 ? tr`${out.length} are down, one of them likely.` : likely ? tr`${out.length} are down, ${likely} of them likely.` : tr`${out.length} are down.`;
}

/** What the light rests on, after the worst (worstLine): one sentence each. */
export function sentence(report: Report) {
  const s = report.summary;
  if (!s) return "";
  const reasons = (s.reasons || []) as string[];
  const total = (s.repeaters_followed ?? s.repeaters_in_service) as number, up = (s.repeaters_followed_up ?? s.repeaters_up) as number;
  const doubt = total - up - outOf(report.nodes).length;   // so that the three add up
  return [
    tr`${fmt(up, 0)} of ${fmt(total, 0)} followed repeaters are up.`,
    outLine(report),
    doubt > 0 && (doubt === 1 ? tr("One is uncertain.") : tr`${doubt} are uncertain.`),
    reasons.includes("traffic_low") && tr`Relayed traffic is at ${pct(s.flow_ratio as number)} of its usual level.`,
    reasons.includes("low_score") && tr("The health score is unusually low."),
  ].filter(Boolean).join(" ");
}
