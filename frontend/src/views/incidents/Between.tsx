// What one province hears of another (report.area_reach): the share of what is sent in one that at least one
// observer of the other received. A province where nobody listens is "not measured", never zero.
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { AreaReach, ReachCell, Report } from "@/lib/report";
import { areaName } from "@/lib/relays";
import { useRoute } from "@/app/route";
import { SelectField } from "@/design/FilterBar";
import { Heat } from "@/design/Heat";
import { List, ListRow } from "@/design/List";
import { Empty } from "@/design/States";
import { Section } from "@/design/ViewPage";
import { Segmented } from "@/design/ui/toggle-group";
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

export function Between({ report }: { report: Report }) {
  const { params, setParams, mode } = useRoute(), r = report.area_reach, expert = mode === "expert";
  useMark(null);
  if (!r?.pairs.length) return <Empty title={tr("Nothing measured between provinces yet.")} />;
  const codes = Object.keys(r.areas), scope: Scope = params.scope === "scoped" ? "scoped" : "unscoped", what = expert && params.what === "all" ? "all" : "text";
  const from = params.area && codes.includes(params.area) ? params.area : codes.reduce((a, b) => (r.areas[b].sent > r.areas[a].sent ? b : a));
  const place = (code: string) => areaName(code, report.areas) || code;
  const rows = codes.map((to) => ({ to, ...reachOf(r, from, to, what, scope) })).sort((a, b) => (b.cell?.share ?? -1) - (a.cell?.share ?? -1));
  const drops = r.pairs.filter((p) => p.trend && p.from !== p.to).map((p) => ({ ...p, by: p.trend!.now - p.trend!.before })).filter((p) => p.by <= -0.1).sort((a, b) => a.by - b.by).slice(0, 5);
  const sent = rows.find((x) => x.cell)?.cell?.sent;
  return (
    <div className="grid gap-9">
      <div>
        <p className="mb-4 text-sm">{tr("Do the messages of one province reach the others? One counts as arrived when at least one observer there received it.")}</p>
        <div className="mb-6 flex flex-wrap items-center gap-2">
          <SelectField label={tr("Sent from")} value={from} onChange={(e) => setParams({ area: e.target.value })} className="w-full">
            {codes.map((c) => <option key={c} value={c}>{tr`From ${place(c)}`}</option>)}
          </SelectField>
          <Segmented label={tr("Region scope")} value={scope} onChange={(v) => setParams({ scope: v === "scoped" ? v : null })}
            options={[{ value: "unscoped", label: tr("Without region") }, { value: "scoped", label: tr("With a region") }]} />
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
