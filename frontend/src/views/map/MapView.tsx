// The map view: the atlas with its layer switches, the reach check and, in Expert, the repeaters
// whose failure would cut part of the mesh off.
import { REPORT } from "@/lib/page";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { nameOf, nodeOf, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { List, ListRow } from "@/design/List";
import { Empty } from "@/design/States";
import { StatusMark } from "@/design/StatusMark";
import { LayerSwitches } from "./LayerSwitches";
import { ReachCard } from "./Reach";

function Cuts({ report }: { report: Report }) {
  const { openNode } = useRoute();
  const impact = Object.entries(((report as { resilience?: { impact?: Record<string, string[]> } }).resilience?.impact) || {})
    .sort((a, b) => b[1].length - a[1].length);
  return (
    <section aria-labelledby="cuts-title" className="mt-6 border-t border-grid pt-5">
      <h2 id="cuts-title" className="type-title text-lg">{tr("Single points of failure")}</h2>
      <p className="mt-2 text-xs text-ink-2">{tr("Cut vertices among live repeaters: removing one disconnects these nodes from the main mesh.")}</p>
      {impact.length ? (
        <List label={tr("Single points of failure")} className="mt-3">
          {impact.map(([pk, cut]) => (
            <ListRow key={pk} mark={<StatusMark status={nodeOf(pk)?.status || "up"} size={14} />} title={nameOf(pk)} onOpen={() => openNode(pk)}
              meta={<><data value={cut.length} className="tabular-nums">{fmt(cut.length, 0)}</data>{" "}
                {tr`nodes cut off if it fails: ${cut.slice(0, 10).map(nameOf).join(", ") + (cut.length > 10 ? "…" : "")}`}</>} />
          ))}
        </List>
      ) : <Empty good title={tr("No single point of failure among live regional repeaters.")} />}
    </section>
  );
}

export function MapView({ report = REPORT }: { report?: Report }) {
  const { mode, params } = useRoute();
  return (
    <div className="pointer-events-none max-lg:pt-[calc(var(--atlas-top)+var(--atlas-h))] lg:absolute lg:inset-0">
      {/* the map is the view; the heading names it for screen readers and takes focus after navigation */}
      <h1 className="sr-only">{tr("Map & topology")}</h1>
      <div data-atlas-cover
        className="pointer-events-auto relative z-[3] bg-surface px-5 py-5 max-lg:border-t max-lg:border-ink lg:absolute lg:top-4 lg:left-4 lg:max-h-[calc(100%-4rem)] lg:w-[24rem] lg:overflow-y-auto lg:rounded lg:border lg:border-ink">
        <ReachCard report={report} focus={params.reach === "1"} />
        {mode === "expert" && <Cuts report={report} />}
      </div>
      <LayerSwitches report={report} />
    </div>
  );
}
