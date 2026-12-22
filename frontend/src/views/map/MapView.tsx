// The map view asks one question at a time, each with its layer and its own address: what is out of service
// (the opening one), whether a radio connects here (#map?reach=1) and where the network hangs by a thread
// (#map?fragile=1). Explicit layer parameters (cov, links, obs…) still win over the question's own.
import { useEffect, useState } from "react";
import { REPORT, useSections } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { nameOf, nodeOf, type Report } from "@/lib/report";
import { areaName, fell, isFollowed, isOut, tally, tallyText, type Repeater } from "@/lib/relays";
import { hashFor, useRoute } from "@/app/route";
import { List, ListRow } from "@/design/List";
import { Empty } from "@/design/States";
import { SectionsNote } from "@/design/SectionsNote";
import { Since } from "@/design/Since";
import { StatusMark } from "@/design/StatusMark";
import { Button } from "@/design/ui/button";
import { Segmented } from "@/design/ui/toggle-group";
import { useAtlas } from "./Atlas";
import { LayerSwitches } from "./LayerSwitches";
import { ReachCard } from "./Reach";

const H2 = "type-title text-lg", SUB = "mt-1 text-sm text-ink-2";
const LIST = 8;
const LINK = "inline-flex min-h-8 items-center underline decoration-ink/30 underline-offset-4 hover:decoration-ink max-lg:min-h-11";

function State({ report }: { report: Report }) {
  const { openNode } = useRoute();
  const now = report.meta.generated, nodes = report.nodes as Repeater[];
  const out = nodes.filter((n) => isOut(n) && isFollowed(n)).sort((a, b) => fell(b, now) - fell(a, now));
  const fresh = out.filter((n) => now - fell(n, now) < 86400).length;
  return (
    <section aria-labelledby="map-title">
      <h2 id="map-title" className={H2}>{!out.length ? tr("No followed repeater is out of service") : out.length === 1 ? tr("One followed repeater is out of service") : tr`${fmt(out.length, 0)} followed repeaters are out of service`}</h2>
      <p className={SUB}>{tallyText(tally(nodes))}{out.length > 0 && " " + tr`Silent for less than a day: ${fresh}.`}</p>
      {out.length > 0 && (
        <List label={tr("Out of service, latest first")} className="mt-3">
          {out.slice(0, LIST).map((n) => (
            <ListRow key={n.pk} mark={<StatusMark status={n.status} size={14} />} title={n.name} meta={areaName(n.area, report.areas)}
              trailing={<>{tr("since")} <Since ts={fell(n, now)} now={now} /></>} onOpen={() => openNode(n.pk)} />
          ))}
        </List>
      )}
      <p className="mt-3 flex flex-wrap gap-x-5 text-sm">
        {out.length > LIST && <a className={LINK} href={hashFor("repeaters", { view: "down" })}>{tr`All ${out.length} out of service`}</a>}
        <a className={LINK} href="#incidents">{tr("Incidents of the week")}</a>
      </p>
    </section>
  );
}

/** Where it gets stuck: the repeaters others hang on, and those close to the legal transmit limit. */
function Weak({ report }: { report: Report }) {
  const { openNode } = useRoute();
  const atlas = useAtlas(), sections = useSections();
  const [shown, setShown] = useState<string | null>(null);
  const impact = Object.entries(((report as { resilience?: { impact?: Record<string, string[]> } }).resilience?.impact) || {})
    .sort((a, b) => b[1].length - a[1].length);
  const show = (pk: string) => { const next = pk === shown ? null : pk; setShown(next);
    atlas?.atlas()?.cut(next);
  };
  const B = report.bottlenecks;
  return (
    <>
      <section aria-labelledby="map-title">
        <h2 id="map-title" className={H2}>{tr("Single points of failure")}</h2>
        <p className={SUB}>{tr("They work, but others reach the network only through them. Pick one to see on the map who would be cut off.")}</p>
        {impact.length ? (
          <List label={tr("Single points of failure")} className="mt-3">
            {impact.map(([pk, cut]) => (
              <ListRow key={pk} mark={<StatusMark status={nodeOf(pk)?.status || "up"} size={14} />} title={nameOf(pk)} current={pk === shown} onOpen={() => show(pk)}
                meta={pk === shown ? <>{tr`Cut off if it stops: ${cut.slice(0, 10).map(nameOf).join(", ") + (cut.length > 10 ? "…" : "")}`}</> : areaName((nodeOf(pk) as Repeater | undefined)?.area, report.areas) || tr("outside the region")}
                trailing={<data value={cut.length} title={tr("Nodes it alone connects")}>{tr`cuts off ${fmt(cut.length, 0)}`}</data>} />
            ))}
          </List>
        ) : <Empty good title={tr("No single point of failure among live regional repeaters.")} />}
        {shown && <Button className="mt-3 max-lg:h-11" onClick={() => openNode(shown)}>{tr`Open ${nameOf(shown)}`}</Button>}
      </section>
      <section aria-labelledby="busy-title" className="mt-6">
        <h2 id="busy-title" className={H2}>{tr("Close to the transmit limit")}</h2>
        {!B ? sections === "ready" ? <p className={SUB}>{tr("Not measured in this report.")}</p> : <SectionsNote /> : <>
          <p className={SUB}>{tr`The law allows ${pct(B.legal_duty)} of the time. Share of the last 24 hours spent transmitting, at least.`}</p>
          {B.busy.length ? (
            <List label={tr("Close to the transmit limit")} className="mt-3">
              {B.busy.map((b) => <ListRow key={b.pk} mark={<StatusMark status={nodeOf(b.pk)?.status || "up"} size={14} />} title={nameOf(b.pk)} trailing={pct(b.duty_24h, 1)} onOpen={() => openNode(b.pk)} />)}
            </List>
          ) : <Empty good title={tr("No repeater comes close to it.")} />}
        </>}
      </section>
    </>
  );
}

export function MapView({ report = REPORT }: { report?: Report }) {
  const { params, setParams } = useRoute();
  const atlas = useAtlas();
  const tab = params.reach === "1" ? "reach" : params.fragile === "1" ? "fragile" : "state";
  const [landed, setLanded] = useState(params.reach === "1");   // a link to the check, not a tab picked here: the focus goes to its button
  // whatever leads away from the weak points (a tab, Back, a link) puts the whole map back
  useEffect(() => { if (tab !== "fragile") atlas?.atlas()?.cut(null); }, [tab, atlas]);
  const pick = (next: string) => { setLanded(false); setParams({ reach: next === "reach" ? 1 : "", fragile: next === "fragile" ? 1 : "" }); };
  return (
    <div className="pointer-events-none max-lg:pt-[calc(var(--atlas-top)+var(--atlas-h))] lg:absolute lg:inset-0">
      {/* the map is the view; the heading names it for screen readers and takes focus after navigation */}
      <h1 className="sr-only">{tr("Map & topology")}</h1>
      <div data-atlas-cover
        className="pointer-events-auto relative z-[3] bg-surface px-5 py-5 max-lg:border-t max-lg:border-ink lg:absolute lg:top-4 lg:left-4 lg:max-h-[calc(100%-4rem)] lg:w-80 xl:w-[24rem] lg:overflow-y-auto lg:rounded lg:border lg:border-ink">
        <Segmented label={tr("What the map shows")} value={tab} onChange={pick} className="mb-4 flex [&>*]:h-auto [&>*]:min-h-10 [&>*]:flex-1 [&>*]:px-1.5 lg:[&>*]:min-h-8"
          options={[{ value: "state", label: tr("State") }, { value: "reach", label: tr("Connect") }, { value: "fragile", label: tr("Weak points") }]} />
        {tab === "reach" ? <ReachCard report={report} focus={landed} /> : tab === "fragile" ? <Weak report={report} /> : <State report={report} />}
      </div>
      <LayerSwitches report={report} />
    </div>
  );
}
