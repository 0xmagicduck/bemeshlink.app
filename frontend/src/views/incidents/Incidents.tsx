// Incidents: what is out, where, since when and why; where the network gets stuck; what one province hears of
// another. A panel over the map, which rings what the panel talks about, with the week to replay at its foot.
import { useEffect, useRef } from "react";
import { useReport, useSections } from "@/lib/page";
import { language, tr } from "@/lib/i18n";
import { outLine, statusPage } from "@/lib/outages";
import type { Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { useAtlas } from "@/views/map/Atlas";
import { SectionsNote } from "@/design/SectionsNote";
import { Segmented } from "@/design/ui/toggle-group";
import { Ground } from "@/views/replay/Ground";
import { useReplay } from "@/views/replay/useReplay";
import { hourName, outAt, Week } from "@/views/replay/Week";
import { Between } from "./Between";
import { Outages } from "./Outages";
import { Stuck } from "./Stuck";

/** What the map singles out: repeaters ringed, or one with all that hangs on it. The camera moves when `scene`
 *  changes, not when a replay changes who is in it; without one, the whole country shows. */
export function useMark(pks: string[] | null, cut: string | null = null, scene: string | null = null) {
  const atlas = useAtlas(), was = useRef<string | null | undefined>(undefined), key = pks?.join();
  useEffect(() => {
    const map = atlas?.atlas();
    if (!map) return;
    map.highlight(cut || !pks?.length ? null : pks, { fit: !!scene && scene !== was.current });
    map.cut(cut);
    const now = cut ?? (pks?.length ? scene : null);
    if (now || was.current === null) { was.current = now; return; }
    // on arrival the panel has just taken its place: the camera waits for it
    const frame = requestAnimationFrame(() => { was.current = null; map.ready?.then(() => was.current === null && map.fit()); });
    return () => cancelAnimationFrame(frame);
  }, [key, cut, scene]);
}

export function Incidents({ report: given }: { report?: Report }) {
  const current = useReport(), report = given ?? current, ready = useSections() === "ready";
  const { params, setParams } = useRoute();
  const replay = useReplay(report);
  const week = report.hours;
  const then = replay.at !== null && week ? outAt(week, replay.at) : null;
  const tab = params.tab === "stuck" || params.tab === "between" ? params.tab : "outages";
  const View = { outages: Outages, stuck: Stuck, between: Between }[tab];
  return (
    <Ground wide float={replay.at === null && !!week} past={!!week && !!replay.past}
      lead={<>
        <h1 className="type-place text-xl">{tr("Incidents")}</h1>
        <p className="mt-1.5 text-sm text-ink-2">{replay.at !== null && week ? then === null ? tr("Nothing was collected during this hour.") : tr`${then} followed repeaters were down on ${hourName(replay.at)}.` : tr`Followed repeaters: ${outLine(report)}`}</p>
        <Segmented label={tr("Kind of trouble")} value={tab} onChange={(v) => setParams({ tab: v === "outages" ? null : v })} className="mt-4 flex max-w-full *:min-w-0 *:flex-1 *:px-1.5 *:leading-tight"
          options={[{ value: "outages", label: tr("Outages") }, { value: "stuck", label: tr("Where it gets stuck") }, { value: "between", label: tr("Between provinces") }]} />
      </>}
      rest={!ready ? <SectionsNote /> : <>
        {replay.at !== null && tab !== "outages" && <p className="mb-5 text-sm font-semibold">{tr("This panel tells the present; only the map shows the past hour.")}</p>}
        <View report={report} replay={replay} />
        <p className="mt-8 flex flex-wrap gap-x-5 border-t border-grid pt-2 text-sm [&_a]:inline-flex [&_a]:min-h-11 [&_a]:items-center [&_a]:underline [&_a]:decoration-ink/30 [&_a]:underline-offset-4">
          <a href={statusPage()}>{tr("Network status, a page to share")}</a>
          <a href={`/api/v1/incidents.atom?${params.area ? `area=${encodeURIComponent(params.area)}&` : ""}lang=${language()}`}>{tr("Atom feed of outages")}</a>
        </p>
      </>}
      foot={<Week fold report={report} replay={replay} />} />
  );
}
