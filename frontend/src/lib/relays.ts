// A repeater's state in plain words, from its silence and its usual pace (old web/js/51-relays.js and
// the helpers of 61-repeaters.js): the table rows, the repeater sheet and, later, the PWA watch.
import { ago, fmt, pct } from "./format";
import { locale, tr } from "./i18n";
import { statusOf } from "./status";
import { nodeOf, placeName, type Node, type Report, type Status } from "./report";

/** The fields of report.nodes[] the repeater views read (analysis.py). */
export interface Repeater extends Node {
  name: string;
  status: Status;
  region?: string | boolean | null;
  importance: number;
  basis?: string;
  gap_h?: number | null;
  rate_h?: number | null;
  last_advert_h?: number | null;
  up7?: number | null;
  up30?: number | null;
  incidents30?: number | null;
  p_alive?: number | null;
  expected_missing?: number | null;
  relays_1h?: number | null;
  relays_24h?: number | null;
  spark?: number[] | null;
  observers?: number | null;
  area?: string | null;
  /** The last sign of life (Unix seconds) and what it was; `last_relay` counts relayed packets only. */
  silent_since?: number | null;
  silent_basis?: "relay" | "advert" | "hour" | null;
  last_relay?: number | null;
  outage_start?: number | null;
  /** Heard often enough for its outages to show within a day: the set the home and /statut count. */
  measurable?: boolean;
  position_status?: "mobile" | "doubtful" | null;
  [key: string]: unknown;
}

/** Problems first: the table's default order and its State sort. */
export const SEVERITY: Record<string, number> = { down: 0, "likely-down": 1, uncertain: 2, idle: 3, up: 4, retired: 5 };

/** A share of time in service; 99.x % keeps its decimal so it never reads as 100 %. */
export const avail = (v: number | null | undefined) => (v === null || v === undefined ? "—" : pct(v, v > 0.99 && v < 1 ? 1 : 0));

/** Its own share: unknown while a silence is on that the record has not declared yet, or 100 % would stand beside an outage. */
export const availOf = (n: Repeater, v: number | null | undefined) => avail(isOut(n) && n.outage_start === null ? null : v);

/** Lower case, no accents: what the filters and the search compare. */
export const searchKey = (value: unknown) => String(value ?? "").toLocaleLowerCase(locale()).normalize("NFD").replace(/\p{Diacritic}/gu, "");

/** The usual interval between two relays, from relays per hour. */
export function every(rateH: number | null | undefined) {
  if (!(rateH! > 0)) return null;
  const min = 60 / rateH!;
  return min < 1 ? `${fmt(Math.max(5, Math.round(min * 12) * 5), 0)} s` : min < 90 ? `${fmt(min, 0)} min` : `${fmt(min / 60, 1)} h`;
}

/** The repeater's area by its public code, or its region's (be-vlg holds be-van). */
export const inArea = (n: Pick<Repeater, "area">, code: string, areas: Report["areas"]) =>
  !!n.area && (n.area === code || (areas?.[n.area] as { parent?: string } | undefined)?.parent === code);
export const areaName = (code: string | null | undefined, areas: Report["areas"]) => {
  const a = code ? areas?.[code] : null;
  return a ? placeName(a as Record<string, unknown>) : "";
};

/** Whether a name holds every word typed; a space, a dash, an underscore and a dot are one. */
export const plain = (value: unknown) => searchKey(value).replaceAll("œ", "oe").replace(/[\s\-_.]+/g, " ").trim();
export const holds = (name: unknown, typed: string) => { const at = plain(name); return plain(typed).split(" ").every((w) => at.includes(w)); };
export const isOut = (n: Pick<Repeater, "status">) => n.status === "down" || n.status === "likely-down";
/** The repeaters every page counts (summary.py): all the known ones, and among them the followed, heard often enough to be judged. */
export const inService = (n: Repeater) => !!n.region && n.status !== "retired";
export const isFollowed = (n: Partial<Repeater> | undefined) => !!n?.region && n.status !== "retired" && n.measurable !== false;
/** Down as every page counts it (pages.py, render.py, summary.py): followed, and its outage declared.
 *  A silence that looks like an outage but is not declared yet is still uncertain.
 *  A report written before the field, shown until a new version's first analysis, has only the state. */
export const isDeclared = (n: Repeater) => isFollowed(n) && (n.outage_start === undefined ? isOut(n) : n.outage_start !== null);
const early = (n: Pick<Repeater, "status" | "outage_start">) => isOut(n) && n.outage_start === null;
/** The state a page names (pages.py: state_of): a repeater heard too rarely to judge is silent, never "down", and an outage
 *  the next analysis has not confirmed yet is uncertain. */
export const stateOf = (n: Pick<Repeater, "status" | "measurable" | "outage_start">) =>
  isOut(n) && n.measurable === false ? { status: "uncertain", label: tr("Silent, rarely heard") }
    : early(n) ? { status: "uncertain", label: tr("Uncertain, outage not confirmed yet") } : { status: n.status, label: statusOf(n.status).label };
/** The mark of a repeater known by its key. */
export const statusAt = (pk: string) => { const n = nodeOf(pk) as Repeater | undefined; return n && stateOf(n).status; };
/** When it fell silent: its last sign of life; the outage was declared later (outage_start). */
export const fell = (n: Repeater, now = 0) => Number(n.silent_since ?? n.outage_start ?? now - (n.gap_h ?? 0) * 3600);

/** Those that are down, the latest to go silent first. */
export const outOf = (nodes: Node[]) => (nodes as Repeater[]).filter(isDeclared).sort((a, b) => fell(b) - fell(a) || (a.pk < b.pk ? -1 : 1));

/** The ones that matter most first, as the home lists them (render.py: by_importance). */
export const byImportance = (nodes: Repeater[]) => [...nodes].sort((a, b) => (b.importance || 0) - (a.importance || 0) || (a.pk < b.pk ? -1 : 1));
/** Those whose outage waits for a second analysis to say the same. */
export const toConfirm = (nodes: Node[]) => (nodes as Repeater[]).filter((n) => isFollowed(n) && early(n)).sort((a, b) => fell(b) - fell(a));

/** How many followed repeaters work, are down or hesitate, and how many are heard too rarely to judge. */
export function tally(nodes: Repeater[]) {
  const t = { followed: 0, up: 0, out: 0, quiet: 0, rare: 0 };
  for (const n of nodes) {
    if (!inService(n)) continue;
    if (!isFollowed(n)) { t.rare++; continue; }
    t.followed++;
    t[isDeclared(n) ? "out" : n.status === "up" ? "up" : "quiet"]++;
  }
  return t;
}
/** What a repeater is counted as, one group each: the followed ones by state, the rarely heard ones together. */
export const groupOf = (n: Repeater) => (n.status === "retired" ? "retired" : n.measurable === false ? "rare" : isDeclared(n) ? "down" : isOut(n) ? "uncertain" : n.status);
export const groupLabel = (g: string) => (g === "rare" ? tr("Rarely heard") : g === "down" ? tr("Down") : statusOf(g).label);
/** The tally in a sentence, the same on every page that counts repeaters. */
export const tallyText = (t: ReturnType<typeof tally>) =>
  (t.followed ? tr`Followed repeaters in service: ${fmt(t.up, 0)} of ${fmt(t.followed, 0)}.` : tr("No repeater is heard often enough here to be followed.")) + (t.rare ? " " + (t.rare === 1 ? tr("One other is heard too rarely to judge.") : tr`${fmt(t.rare, 0)} others are heard too rarely to judge.`) : "");

/** What a reader should know beside the name: heard too rarely, never seen relaying, or not where its advert says. */
export function relayTags(n: Repeater): [label: string, title: string][] {
  const tags: [string, string][] = [];
  if (!n.region || n.status === "retired") return tags;
  if (n.position_status === "mobile") tags.push([tr("mobile"), tr("Its declared position changes: it is left out of the coverage map.")]);
  if (n.position_status === "doubtful") tags.push([tr("position in doubt"), tr("All its links are too long for the position it declares: it is left out of the coverage map.")]);
  if (n.status === "up" && n.last_relay === null) tags.push([tr("no relay seen"), tr("Only its adverts were heard. It may relay where no observer listens.")]);
  else if (n.measurable === false && n.status !== "idle") tags.push([tr("rarely heard"), tr("Heard too rarely to measure its outages: a long silence is ordinary for it.")]);
  return tags;
}

type Told = { type?: unknown } & Pick<Repeater, "status" | "rate_h" | "gap_h" | "last_advert_h" | "silent_basis" | "silent_since" | "measurable" | "outage_start">;
/** Read beside the state, which it does not repeat. `now`: the report's time, so that "no sign of life" counts from the last relay or advert, whichever came last. */
export function relayStory(n: Told, now?: number) {
  const usual = every(n.rate_h), gap = ago(n.gap_h);
  if (n.type === "chat") return tr`Last heard ${ago(n.gap_h ?? n.last_advert_h)} ago.`;      // a phone's radio: it does not relay, and switching it off is no outage
  if (isOut(n) && n.measurable === false) return tr`Silent for ${gap}. It is heard too rarely to know whether it is down.`;
  if (early(n)) return tr`Silent for ${gap}, longer than usual. A second analysis has to find it silent before it counts as an outage.`;
  switch (n.status) {
    case "up": return n.silent_basis === "advert" ? tr`Its adverts arrive: the last one ${gap} ago. No relayed message was heard since.`
      : usual ? tr`Relays normally, about every ${usual}. Last heard ${gap} ago.` : tr`Relays normally. Last heard ${gap} ago.`;
    case "uncertain":
      // rarely heard: the silence says nothing; long and out of character: worth a look; else wait and see
      if (n.measurable === false) return tr`Silent for ${gap}, but it is heard too rarely to conclude anything.`;
      return !usual ? tr`Quieter than usual: silent for ${gap}.` : (n.gap_h ?? 0) >= 4 && n.gap_h! * n.rate_h! >= 10
        ? tr`Silent for ${gap} while it usually relays every ${usual}: worth checking now.`
        : tr`Quieter than usual: silent for ${gap} while it usually relays every ${usual}.`;
    case "likely-down": case "down": return usual ? tr`Silent for ${gap} while it usually relays every ${usual}.` : tr`Silent for ${gap}.`;
    case "idle": return tr`Announces itself (last advert ${ago(n.last_advert_h)} ago) but no relayed message has been seen.`;
    default: return tr`No sign of life for ${ago(now && n.silent_since ? (now - n.silent_since) / 3600 : n.last_advert_h ?? n.gap_h)}.`;
  }
}
