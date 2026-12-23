// The outages: those under way, then those of the last 7 days that ended. Each unfolds what was seen at that moment,
// what it changed for the mesh and what its owner can check. A cause is an observation; "unknown" is the usual one.
import { useEffect, useState } from "react";
import { duration, fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { causeText, checkText, importantOut, provinces, sharePage, worstLine } from "@/lib/outages";
import { nameOf, nodeOf, type Incident, type Problem, type Report, type UptimeWeek } from "@/lib/report";
import { areaName, inArea, isFollowed, toConfirm, type Repeater, statusAt } from "@/lib/relays";
import { useRoute } from "@/app/route";
import { SelectField } from "@/design/FilterBar";
import { Tag } from "@/design/List";
import { Since } from "@/design/Since";
import { Empty } from "@/design/States";
import { StatusMark } from "@/design/StatusMark";
import { Section } from "@/design/ViewPage";
import { Accordion, AccordionItem } from "@/design/ui/accordion";
import { Button } from "@/design/ui/button";
import { Segmented } from "@/design/ui/toggle-group";
import type { Replay } from "@/views/replay/useReplay";
import { hourName, outAt } from "@/views/replay/Week";
import { Findings } from "./Findings";
import { useMark } from "./Incidents";

const PAGE = 15;
const fell = (i: Incident) => i.last ?? i.start;
const known = (i: Incident) => isFollowed(nodeOf(i.pk) as Repeater | undefined);
const id = (i: Incident) => `${i.pk}:${i.start}`;

/** Repeaters by name, each opening its record. */
export function Named({ pks }: { pks: string[] }) {
  const { openNode } = useRoute();
  return (
    <ul className="mt-1.5 flex flex-wrap gap-1.5">
      {pks.map((pk) => (
        <li key={pk}><button type="button" onClick={() => openNode(pk)}
          className="flex min-h-8 items-center gap-1.5 rounded border border-[var(--rule-2)] px-2 text-left text-sm [overflow-wrap:anywhere] hover:border-ink max-lg:min-h-11">
          <StatusMark status={statusAt(pk) || "idle"} size={12} />{nameOf(pk)}</button></li>
      ))}
    </ul>
  );
}

const Point = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div><dt className="text-xs font-semibold text-ink-2">{title}</dt><dd className="text-pretty">{children}</dd></div>
);

function Detail({ i }: { i: Incident }) {
  const { openNode, mode } = useRoute();
  const cut = i.impact.cut ?? [], n = i.impact.n_cut ?? 0, before = i.impact.relays_24h_before;
  const e = i.cause.evidence as { nodes?: string[]; observers?: string[] } | undefined, seen = e?.nodes ?? e?.observers;
  return (
    <div className="pl-7 text-sm">
      <dl className="grid gap-3">
        <Point title={tr("What was seen")}>{causeText(i.cause)}{seen && <Named pks={seen} />}</Point>
        {(before !== null || n > 0) && (
          <Point title={tr("Effect on the mesh")}>
            {before !== null && tr`It relayed ${fmt(before, 0)} times in the 24 hours before.`}{" "}
            {n > 0 && <>{n === 1 ? tr("One repeater lost its only known path:") : tr`${n} repeaters lost their only known path:`}<Named pks={cut} /></>}
          </Point>
        )}
        {i.end === null && <Point title={tr("If it is yours")}>{checkText(i.action)}</Point>}
        {mode === "expert" && (
          <Point title={tr("Record")}>
            {i.last !== null && <>{tr("Last sign of life")} {hourName(i.last)} · </>}{tr("declared")} {hourName(i.start)}{i.end !== null && <> · {tr("heard again")} {hourName(i.end)}</>}
            {" · "}{tr("importance")} {fmt(i.importance, 2)}
          </Point>
        )}
      </dl>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" className="max-lg:h-11" onClick={() => openNode(i.pk)}>{tr("Open its record")}</Button>
        <Button asChild size="sm" variant="quiet" className="max-lg:h-11"><a href={sharePage(i.pk)}>{tr("Page to share")}</a></Button>
      </div>
    </div>
  );
}

function Rows({ report, items, now, past, listed = items.length, open = "", children }: { /** Another way on, beside the one to the rest of the list. */ children?: React.ReactNode; report: Report; items: Incident[]; now: number; past?: boolean; listed?: number; /** The unfolded one: listed however far down it is. */ open?: string }) {
  const [more, setShown] = useState(PAGE), shown = Math.max(more, items.findIndex((i) => id(i) === open) + 1), left = items.length - shown;
  return (
    <>
      {items.slice(0, shown).map((i) => {
        const n = i.impact.n_cut ?? 0, area = areaName(i.area, report.areas);
        return (
          <AccordionItem key={id(i)} value={id(i)} className="border-b! border-grid" head={
            <span id={"o" + id(i)} className="flex items-start gap-3">
              <span className="mt-[3px] flex w-4 shrink-0 justify-center"><StatusMark status={i.end === null ? i.status : "up"} size={14} /></span>
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-semibold leading-snug [overflow-wrap:anywhere]">{nameOf(i.pk)} {n > 0 && <Tag>{n === 1 ? tr("cuts off 1") : tr`cuts off ${n}`}</Tag>}{!known(i) && <Tag>{tr("rarely heard")}</Tag>}</span>
                <span className="block text-xs text-ink-2">{area}{area && " · "}{i.end === null ? <>{tr("silent since")} <Since ts={fell(i)} now={now} past={past} /></> : <>{tr("heard again")} <Since ts={i.end} now={now} /></>}
                  {i.cause.code !== "unknown" && <> · {tr("a possible cause")}</>}</span>
              </span>
              <span className="shrink-0 pt-px text-sm tabular-nums">{duration((i.end ?? now) - fell(i))}</span>
            </span>
          }><Detail i={i} /></AccordionItem>
        );
      })}
      <div className="mt-3 flex flex-wrap items-center gap-2 empty:hidden">
        {left > 0 && <Button className="max-lg:h-11" size="sm" onClick={() => setShown(shown + 40)}>{left > 40 ? tr`Show 40 more of ${left}` : tr`Show the rest (${left})`}</Button>}
        {children}
      </div>
      {listed > items.length && <p className="mt-2 text-xs text-ink-2">{tr`${listed - items.length} lesser ones are not listed.`}</p>}
    </>
  );
}

/** This week against the last, on the same repeaters; until the record allows it, from when it will. */
export function Weeks({ report, area }: { report: Report; area: string }) {
  const week = (report.uptime as { week?: UptimeWeek } | undefined)?.week;
  if (!week) return null;
  const w = area ? week.areas[area] : week;
  const rows = week.reason || !w ? [] : ([
    [tr("Outages"), w.outages, (v: number) => fmt(v, 0)], [tr("Time in service"), w.up, (v: number) => pct(v, 1)], [tr("Relays"), w.relays, (v: number) => fmt(v, 0)],
  ] as [string, [number, number] | undefined, (v: number) => string][]).filter(([, v]) => v);
  return (
    <Section title={tr("This week against the last")} className="mt-8">
      {rows.length ? (
        <table className="w-full text-sm tabular-nums">
          <thead className="text-xs text-ink-2"><tr className="border-b border-ink [&>*]:py-1 [&>*]:text-right [&>*]:font-normal"><td /><th scope="col">{tr("Last 7 days")}</th><th scope="col">{tr("The 7 before")}</th></tr></thead>
          <tbody>{rows.map(([name, v, f]) => (
            <tr key={name} className="border-b border-grid [&>*]:py-1.5"><th scope="row" className="text-left font-normal">{name}</th><td className="text-right font-semibold">{f(v![0])}</td><td className="text-right">{f(v![1])}</td></tr>
          ))}</tbody>
        </table>
      ) : <p className="text-sm text-ink-2">{week.from && week.reason ? tr`Two weeks measured by the same rule are needed: from ${hourName(week.from)}.` : tr("Not enough was collected to compare.")}</p>}
    </Section>
  );
}

export function Outages({ report, replay }: { report: Report; replay: Replay }) {
  const { params, setParams } = useRoute();
  // ?repeater=: a link to the outage of one repeater, its latest
  const asked = report.incidents?.items.filter((i) => i.pk === params.repeater).sort((a, b) => b.start - a.start)[0];
  const [open, setOpen] = useState(asked ? id(asked) : "");
  const now = report.meta.generated, sec = report.incidents, at = replay.at;
  const area = params.area ?? "", state = params.state ?? "", rare = params.rare === "1" || !!asked && asked.end === null && !known(asked);
  const all = sec?.items ?? [], key = params.key === "1", main = new Set(key ? importantOut(report).map((n) => n.pk) : []);
  const here = all.filter((i) => (!area || inArea(i, area, report.areas)) && (!key || main.has(i.pk)));
  const doubt = at === null && !key ? toConfirm(report.nodes).filter((n) => !area || inArea(n, area, report.areas)) : [];
  const seldom = here.filter((i) => i.end === null && !known(i));
  const live = here.filter((i) => i.end === null && (rare || known(i))).sort((a, b) => fell(b) - fell(a));
  const ended = here.filter((i) => i.end !== null).sort((a, b) => b.end! - a.end!);
  // at a past hour: the same repeaters the strip counts, told as they stood then
  const lost = new Set(replay.past?.out.map((o) => o.pk));
  const then = at === null ? null : here.filter((i) => (replay.past ? lost.has(i.pk) : known(i)) && fell(i) < at + 3600 && (i.end === null || i.end > at))
    .sort((a, b) => fell(b) - fell(a)).map((i) => ({ ...i, end: null, status: replay.past?.codes[i.pk]?.toUpperCase() === "L" ? "likely-down" as const : "down" as const }));
  const total = at !== null && report.hours ? outAt(report.hours, at) : undefined, dark = total === null;   // null: nobody listened
  const count = !then || area ? then?.length ?? 0 : Math.max(total ?? 0, then.length);   // the report lists the main ones only
  const closed = key ? ended.length : !area ? sec?.counts.closed_7d ?? 0 : sec?.areas_closed?.[area] ?? ended.length;   // the report lists the main ones only
  const groups = (sec?.groups ?? []).filter((g) => (!area || g.area === area) && at === null);
  const item = all.find((i) => id(i) === open), group = groups.find((g) => `g${g.from}` === open);
  useMark(item ? [item.pk, ...(item.impact.cut ?? [])] : group ? group.nodes : area || key ? (then ?? (state === "closed" ? ended : live)).map((i) => i.pk) : null, null, open + area + (key ? "!" : ""));
  useEffect(() => {
    if (!asked) return;
    setOpen(id(asked));
    document.getElementById("o" + id(asked))?.scrollIntoView({ block: "center" });
  }, [params.repeater]);
  if (!sec) return <Empty title={tr("This report has no record of outages.")} />;
  return (
    <>
      <div className="mb-5 grid gap-2">
        <SelectField label={tr("Province")} value={area} onChange={(e) => { setOpen(""); setParams({ area: e.target.value, repeater: null }); }} className="w-full">
          <option value="">{tr("All of Belgium")}</option>
          {provinces(report).map((code) => <option key={code} value={code}>{areaName(code, report.areas)}</option>)}
        </SelectField>
        {key && at === null && (
          <p className="flex flex-wrap items-center gap-x-3 text-sm"><b className="font-semibold">{worstLine(report) || tr("No important repeater is down.")}</b>
            <Button size="sm" variant="quiet" className="max-lg:h-11" onClick={() => { setOpen(""); setParams({ key: null }); }}>{tr("Show every outage")}</Button></p>
        )}
        {at === null && !key && (
          <Segmented label={tr("State")} value={state || "all"} onChange={(v) => setParams({ state: v === "all" ? null : v })} className="flex max-w-full *:min-w-0 *:flex-auto *:px-1.5"
            options={[{ value: "all", label: tr("All outages") }, { value: "open", label: <>{tr("Under way")} {live.length}</> }, { value: "closed", label: <>{tr("Ended")} {closed}</> }]} />
        )}
      </div>
      <Accordion type="single" collapsible value={open} onValueChange={setOpen}>
        {then ? (
          <Section title={tr`Down on ${hourName(at!)}`} aside={dark ? undefined : count === 1 ? tr("One outage") : tr`${count} outages`}>
            {then.length && !dark ? <Rows key={area + at} report={report} items={then} now={at!} past listed={count} /> : <Empty title={dark ? tr("Nothing was collected during this hour.") : tr("No outage on record at that hour.")} />}
          </Section>
        ) : <>
          {state !== "closed" && (
            <Section title={tr("Under way")} aside={tr("the latest to go silent first")}>
              {!live.length && <Empty good title={area ? tr`No followed repeater is down: ${areaName(area, report.areas)}` : tr("No followed repeater is down.")} />}
              <Rows key={area + rare + key} report={report} items={live} now={now} open={open}>
                {seldom.length > 0 && <Button size="sm" variant="quiet" className="first:-ml-3 max-lg:h-11" onClick={() => setParams({ rare: rare ? null : 1, repeater: null })}>
                  {rare ? tr("Leave out the rarely heard") : tr`Also show the rarely heard (${seldom.length})`}</Button>}
              </Rows>
            </Section>
          )}
          {doubt.length > 0 && state !== "closed" && (
            <Section title={tr("To be confirmed")} aside={tr("silent for longer than usual; the next analysis will tell")} className="mt-8"><Named pks={doubt.map((n) => n.pk)} /></Section>
          )}
          {groups.length > 0 && !key && (
            <Section title={tr("Fell silent together")} className="mt-8">
              {groups.map((g) => (
                <AccordionItem key={g.from} value={`g${g.from}`} className="border-y! border-grid" head={
                  <span className="block text-sm"><b className="font-semibold">{tr`${g.n} repeaters in the same hour`}</b><span className="block text-xs text-ink-2">{areaName(g.area, report.areas)} · {hourName(g.from)}</span></span>}>
                  <p className="text-sm">{tr("Chance rarely makes such a group: look for what they share, such as a power supply or an observer.")}</p><Named pks={g.nodes} />
                </AccordionItem>
              ))}
            </Section>
          )}
          {state !== "open" && !key && (
            <Section title={tr("Ended in the last 7 days")} aside={tr("the latest to return first")} className={state === "closed" ? undefined : "mt-8"}>
              {ended.length ? <Rows key={area} report={report} items={ended} now={now} open={open} listed={closed} />
                : <Empty title={tr("No outage ended here in the last 7 days.")} />}
            </Section>
          )}
        </>}
      </Accordion>
      {at === null && <Weeks report={report} area={area} />}
      {at === null && !area && <Findings problems={((report.summary?.problems || []) as Problem[]).filter((p) => p.kind !== "repeaters_down")} />}
      <p className="mt-8 text-xs text-ink-2">{tr("An outage is a silence far longer than the repeater's own pace. A repeater nobody listens to looks silent too: those heard too rarely are kept apart.")}</p>
    </>
  );
}
