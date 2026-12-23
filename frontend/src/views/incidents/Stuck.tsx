// Where the network gets stuck (report.bottlenecks): repeaters close to the legal time on air, repeaters that alone
// hold others, how busy the channel is in each province, and the hours that carried the most.
import { useState } from "react";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { checkText } from "@/lib/outages";
import { nameOf, type Report } from "@/lib/report";
import { areaName, statusAt } from "@/lib/relays";
import { useRoute } from "@/app/route";
import { List, ListRow, Tag } from "@/design/List";
import { Empty } from "@/design/States";
import { StatusMark } from "@/design/StatusMark";
import { Section } from "@/design/ViewPage";
import { Columns } from "@/design/charts";
import { Accordion, AccordionItem } from "@/design/ui/accordion";
import { Button } from "@/design/ui/button";
import type { Replay } from "@/views/replay/useReplay";
import { hourName } from "@/views/replay/Week";
import { useMark } from "./Incidents";
import { Named } from "./Outages";

/** A share of a scale whose end means something (a legal limit, the busiest place). */
export const Meter = ({ share }: { share: number }) => (
  <span aria-hidden className="mt-1.5 mb-0.5 block h-1.5 border-r-2 border-ink bg-[var(--rule)]"><span className="block h-full bg-[var(--data)]" style={{ width: `${100 * Math.min(1, share)}%` }} /></span>
);

export function Stuck({ report, replay }: { report: Report; replay: Replay }) {
  const { openNode, mode } = useRoute();
  const [open, setOpen] = useState(""), [every, setEvery] = useState(false);
  const b = report.bottlenecks, single = b?.single ?? [], expert = mode === "expert";
  const busy = (every || expert ? b?.busy : b?.busy.slice(0, 5)) ?? [];
  useMark([...busy, ...single].map((x) => x.pk), open || null);   // those the panel names, as the map key says
  if (!b) return <Empty title={tr("This report does not say where the network gets stuck.")} />;
  const c = b.channel;
  const areas = Object.entries(c.areas).sort((x, y) => (y[1].load ?? -1) - (x[1].load ?? -1)), most = Math.max(0.01, ...areas.map(([, a]) => a.load ?? 0));
  return (
    <div className="grid gap-9">
      <Section title={tr("Repeaters short of air time")} aside={tr`Full bar: the legal limit, ${pct(b.legal_duty)} of the time.`}>
        {busy.length ? <>
          <List label={tr("Repeaters short of air time")}>
            {busy.map((x) => (
              <ListRow key={x.pk} mark={<StatusMark status={statusAt(x.pk)} size={14} />} onOpen={() => openNode(x.pk)} trailing={<span className="inline-block min-w-24">{tr`at least ${pct(x.duty_24h, 1)}`}</span>}
                title={<>{nameOf(x.pk)} {x.single && <Tag>{tr("holds others alone")}</Tag>}</>}
                meta={<><Meter share={x.duty_24h / b.legal_duty} />{expert && tr`last hour ${pct(x.duty_1h, 1)} · ${pct(x.share, 1)} of all relays`}</>} />
            ))}
          </List>
          {b.busy.length > busy.length && <Button size="sm" className="mt-3 max-lg:h-11" onClick={() => setEvery(true)}>{tr`Show all ${b.busy.length}`}</Button>}
          <p className="mt-3 text-sm text-ink-2">{tr("Past the limit, a repeater may no longer transmit.")}</p>
          <dl className="mt-2 text-sm"><dt className="text-xs font-semibold text-ink-2">{tr("If it is yours")}</dt><dd>{checkText("lower_traffic")}</dd></dl>
        </> : <Empty good title={tr("No repeater comes close to the limit.")} />}
      </Section>
      <Section title={tr("Held by one repeater")} aside={tr("If it stops, those behind it lose the only path seen in 7 days.")}>
        {single.length ? (
          <Accordion type="single" collapsible value={open} onValueChange={setOpen} className="border-t border-ink">
            {single.map((x) => (
              <AccordionItem key={x.pk} value={x.pk} head={
                <span className="flex items-start gap-3 text-sm"><span className="mt-[3px] flex w-4 shrink-0 justify-center"><StatusMark status={statusAt(x.pk)} size={14} /></span>
                  <span className="min-w-0 flex-1 font-semibold [overflow-wrap:anywhere]">{nameOf(x.pk)}</span><span>{x.n_cut === 1 ? tr("1 behind it") : tr`${x.n_cut} behind it`}</span></span>}>
                <div className="pl-7"><Named pks={x.cut} /><p className="mt-2 text-sm">{tr("A repeater nearby, or a better antenna on a neighbour, would add a second path.")}</p>
                  <Button size="sm" className="mt-3 max-lg:h-11" onClick={() => openNode(x.pk)}>{tr("Open its record")}</Button></div>
              </AccordionItem>
            ))}
          </Accordion>
        ) : <Empty good title={tr("Every repeater has a second path.")} />}
      </Section>
      <Section title={tr("How busy the channel is")} aside={tr("Share of the time the channel is taken, estimated at the repeaters of each province. Everyone shares it: the busier, the more messages collide.")}>
        <List label={tr("How busy the channel is")}>
          {areas.map(([code, a]) => (
            <ListRow key={code} title={areaName(code, report.areas) || code} trailing={<span className="inline-block min-w-12">{a.load === null ? tr("not measured") : pct(a.load)}</span>}
              meta={<>{a.load !== null && <Meter share={a.load / most} />}
                {a.repeaters < 5 ? tr`only ${a.repeaters} repeaters to judge by` : a.peak && <>{tr("busiest")} {hourName(a.peak.hour)}{expert && tr` · ${fmt(a.peak.ratio, 1)}× its mean hour`}</>}</>} />
          ))}
        </List>
        {c.median !== null && <p className="mt-3 text-sm text-ink-2">{tr`${c.measured_at} observers measure it directly: ${pct(c.median)} for the middle one`}{c.observers[0] && <>, {tr`${pct(c.observers[0].load)} for the busiest, ${nameOf(c.observers[0].id)}`}</>}.</p>}
      </Section>
      {b.worst_hours.length > 0 && (
        <Section title={tr("The busiest hours of the week")} aside={tr("Pick one to see the map as it was.")}>
          <ul className="flex flex-wrap gap-2">
            {b.worst_hours.map((h) => (
              <li key={h.t}><Button size="sm" className="font-normal max-lg:h-11" aria-pressed={replay.at === h.t} onClick={() => replay.pick(h.t)}>{hourName(h.t)} <b>{tr`${fmt(h.ratio, 1)}× the usual`}</b></Button></li>
            ))}
          </ul>
          {expert && <div className="mt-4"><Columns xName={tr("Hour of the day")} unit={tr("Seconds on air, median of the week")} height={150} items={b.by_hour.flatMap((v, h) => (v === null ? [] : [{ label: String(h), value: v }]))} /></div>}
        </Section>
      )}
    </div>
  );
}
