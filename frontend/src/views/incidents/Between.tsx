// What one province hears of another (report.area_reach): the share of what is sent in one that at least one
// observer of the other received. A province where nobody listens is "not measured", never zero.
import { useEffect, useMemo, useRef } from "react";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { stuckLine, stuckPairs } from "@/lib/outages";
import type { AreaReach, ReachCell, Report } from "@/lib/report";
import { areaName } from "@/lib/relays";
import { useRoute } from "@/app/route";
import { useAtlas, type AreaFill } from "@/views/map/Atlas";
import { anchor } from "@/design/AreaMap";
import { SelectField } from "@/design/FilterBar";
import { Heat } from "@/design/Heat";
import { List, ListRow } from "@/design/List";
import { Empty } from "@/design/States";
import { Section } from "@/design/ViewPage";
import { Segmented } from "@/design/ui/toggle-group";
import type { Replay } from "@/views/replay/useReplay";
import { REACH_STEPS } from "./reach";
import { useMark } from "./Incidents";
import { Meter } from "./Stuck";

type Scope = "unscoped" | "scoped";
/** What is known of the way from one province to another: a share, too few messages, or why nothing is. */
export function reachOf(r: AreaReach, from: string, to: string, what: "text" | "all", scope: Scope): { cell?: ReachCell; why?: string } {
  const there = r.areas[to];
  if (!there?.measured) return { why: there?.reason === "deaf" ? tr("not measured: its observers hear too little") : tr("not measured: no observer there") };
  if (!there.scopes.includes(scope)) return { why: scope === "scoped" ? tr("not measured: no observer there hears messages with a region") : tr("not measured: no observer there hears messages without a region") };
  const cell = r.pairs.find((p) => p.from === from && p.to === to)?.[what][scope];
  if (!cell?.sent) return { why: tr("nothing was sent") };
  return cell.share === null ? { why: tr`too few to say (${cell.sent} sent)` } : { cell };
}

const step = (share: number) => 1 + REACH_STEPS.filter((s) => share < s).length;

/** The provinces on the map, filled by what each hears of the one chosen; a click chooses another. */
function useFills(fills: Record<string, AreaFill> | null, onPick: (code: string) => void) {
  const atlas = useAtlas(), pick = useRef(onPick);
  pick.current = onPick;
  useEffect(() => {
    if (!atlas) return;
    atlas.atlas()?.areas(fills);
    atlas.onArea.current = (code) => pick.current(code);
    return () => { atlas.onArea.current = null; atlas.atlas()?.areas(null); };
  }, [atlas, fills]);
}

export function Between({ report, replay }: { report: Report; replay: Replay }) {
  const { params, setParams, mode } = useRoute(), r = report.area_reach, expert = mode === "expert";
  useMark(null);
  const codes = Object.keys(r?.areas ?? {}), scope: Scope = params.scope === "scoped" ? "scoped" : "unscoped", what = expert && params.what === "all" ? "all" : "text";
  const stuck = useMemo(() => stuckPairs(report), [report]), now = replay.at === null;
  // the province that gets the least through is the one to look at first
  const from = params.area && codes.includes(params.area) ? params.area : stuck[0]?.from ?? (codes.length ? codes.reduce((a, b) => (r!.areas[b].sent > r!.areas[a].sent ? b : a)) : "");
  const place = (code: string) => areaName(code, report.areas) || code;
  useFills(useMemo(() => {
    if (!r?.pairs.length || !now) return null;
    const at = codes.map((c) => ({ c, at: anchor((report.areas?.[c] as { outline?: [number, number][][] } | undefined)?.outline ?? [[[0, 0]]]) }));
    return Object.fromEntries(at.map(({ c, at: [lat, lon] }) => {
      const { cell } = reachOf(r, from, c, what, scope), around = at.some((o) => o.c !== c && Math.hypot(o.at[0] - lat, (o.at[1] - lon) * 0.64) < 0.2) && c !== "be-bru";
      return [c, { step: cell ? step(cell.share!) : 0, name: place(c), text: cell ? pct(cell.share) : "", at: [lat, lon + (around ? 0.42 : 0)] as [number, number], from: c === from }];   // Flemish Brabant's label stands beside Brussels
    }));
  }, [report, from, what, scope, now]), (code) => setParams({ area: code }));
  if (!r?.pairs.length) return <Empty title={tr("Nothing measured between provinces yet.")} />;
  const rows = codes.map((to) => ({ to, ...reachOf(r, from, to, what, scope) })).sort((a, b) => (b.cell?.share ?? -1) - (a.cell?.share ?? -1));
  const drops = r.pairs.filter((p) => p.trend && p.from !== p.to).map((p) => ({ ...p, by: p.trend!.now - p.trend!.before })).filter((p) => p.by <= -0.1).sort((a, b) => a.by - b.by).slice(0, 5);
  const sent = rows.find((x) => x.cell)?.cell?.sent;
  return (
    <div className="grid gap-9">
      <div>
        {stuck.length > 0 && scope === "unscoped" && (
          <ul className="mb-3 grid gap-1 text-base font-semibold text-pretty">
            {stuck.slice(0, expert ? undefined : 2).map((s) => <li key={s.from}><button type="button" aria-pressed={s.from === from} onClick={() => setParams({ area: s.from })}
              className={s.from === from ? "text-left" : "text-left text-sm font-normal underline decoration-ink/30 underline-offset-2 hover:decoration-ink"}>{stuckLine(report, s)}</button></li>)}
          </ul>
        )}
        <p className="mb-4 text-sm text-ink-2">{tr("Do the messages of one province reach the others? One counts as arrived when at least one observer there received it.")}</p>
        <div className="mb-6 flex flex-wrap items-center gap-2">
          <SelectField label={tr("Sent from")} value={from} onChange={(e) => setParams({ area: e.target.value })} className="w-full">
            {codes.map((c) => <option key={c} value={c}>{tr`From ${place(c)}`}</option>)}
          </SelectField>
          <Segmented label={tr("Kind of message")} value={scope} onChange={(v) => setParams({ scope: v === "scoped" ? v : null })}
            options={[{ value: "unscoped", label: tr("Messages open to all") }, { value: "scoped", label: tr("Messages kept to a region") }]} />
          {expert && <Segmented label={tr("What was sent")} value={what} onChange={(v) => setParams({ what: v === "all" ? v : null })} options={[{ value: "text", label: tr("Messages") }, { value: "all", label: tr("Everything") }]} />}
          <p className="w-full text-xs text-ink-2">{tr("A region scope keeps a message among the repeaters that carry that region.")}</p>
        </div>
        <Section title={tr("Where these messages arrive")} aside={sent ? tr`${fmt(sent, 0)} sent in ${fmt(r.window_h, 0)} h` : undefined}>
          <List label={tr("Where these messages arrive")}>
            {rows.map(({ to, cell, why }) => (
              <ListRow key={to} title={to === from ? tr`${place(to)}, itself` : place(to)} trailing={cell ? <b className="inline-block min-w-12 text-base">{pct(cell.share)}</b> : undefined}
                meta={cell ? <><Meter share={cell.share!} />{expert && <>{tr`${cell.heard} of ${cell.sent} heard`}{cell.ci95 && tr` · 95% range ${pct(cell.ci95[0])}–${pct(cell.ci95[1])}`}</>}</> : why} />
            ))}
          </List>
        </Section>
      </div>
      {expert && (
        <Section title={tr("Every pair")} aside={tr("Down: sent from. Across: heard in.")}>
          <Heat label={tr("Every pair")} every={1} onRow={(code) => setParams({ area: code })} cols={codes.map((c) => ({ key: c, label: c.slice(3).toUpperCase(), title: "→ " + place(c) }))}
            rows={codes.map((a) => ({ key: a, name: place(a), cells: codes.map((b) => { const { cell, why } = reachOf(r, a, b, what, scope); return { value: cell?.share ?? null, label: cell ? tr`${pct(cell.share)} of ${cell.sent}` : why! }; }) }))} />
        </Section>
      )}
      {expert && drops.length > 0 && (
        <Section title={tr("Hears less than before")} aside={tr("Mean per observer, everything sent without a region. These figures do not compare with those above.")}>
          <List label={tr("Hears less than before")}>
            {drops.map((p) => <ListRow key={p.from + p.to} title={`${place(p.from)} → ${place(p.to)}`} meta={tr`${p.trend!.observers} observers, ${p.trend!.days} days before`} trailing={<>{pct(p.trend!.before)} → <b>{pct(p.trend!.now)}</b></>} />)}
          </List>
        </Section>
      )}
    </div>
  );
}
