// Incidents: what is out, where, since when and why; where the network gets stuck; what one province hears of
// another. A panel over the map, which rings what the panel talks about, with the week to replay at its foot.
import { useEffect, useRef } from "react";
import { useReport, useSections } from "@/lib/page";
import { language, tr } from "@/lib/i18n";
import { followedOut, silentSince, statusPage } from "@/lib/outages";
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

/** What the map singles out: repeaters ringed, or one with all that hangs on it. */
export function useMark(pks: string[] | null, cut: string | null = null, fit = true) {
  const atlas = useAtlas(), was = useRef(false), key = pks?.join();
  useEffect(() => {
    const map = atlas?.atlas();
    if (!map) return;
    map.highlight(cut || !pks?.length ? null : pks, { fit });
    map.cut(cut);
    const on = !!cut || (fit && !!pks?.length);
    if (was.current && !on) map.fit();   // let go: the whole country again
    was.current = on;
  }, [key, cut, fit]);
}

export function Incidents({ report: given }: { report?: Report }) {
  const current = useReport(), report = given ?? current, ready = useSections() === "ready";
  const { params, setParams } = useRoute();
  const replay = useReplay(report), atlas = useAtlas();
  const out = followedOut(report), fresh = out.filter((n) => report.meta.generated - silentSince(n) < 86400).length;
  const week = report.hours;
  const then = replay.at !== null && week ? outAt(week, replay.at) : null;
  const tab = params.tab === "stuck" || params.tab === "between" ? params.tab : "outages";
  // this panel leaves less of the map than the home's
  useEffect(() => { const frame = requestAnimationFrame(() => { const map = atlas?.atlas(); map?.ready?.then(() => map.fit(false)); }); return () => cancelAnimationFrame(frame); }, []);
  const View = { outages: Outages, stuck: Stuck, between: Between }[tab];
  return (
    <Ground wide past={!!week && !!replay.past}
      lead={<>
        <h1 className="type-place text-xl">{tr("Incidents")}</h1>
        <p className="mt-1.5 text-sm text-ink-2">{replay.at !== null && week ? then === null ? tr("Nothing was collected during this hour.") : tr`${then} followed repeaters were out on ${hourName(replay.at)}.` : !out.length ? tr("No followed repeater is out.")
          : tr`${out.length} followed repeaters are out now, ${fresh} of them for less than a day.`}</p>
        <Segmented label={tr("Kind of trouble")} value={tab} onChange={(v) => setParams({ tab: v === "outages" ? null : v })} className="mt-4 flex max-w-full *:min-w-0 *:flex-1 *:px-1.5 *:leading-tight"
          options={[{ value: "outages", label: tr("Outages") }, { value: "stuck", label: tr("Where it gets stuck") }, { value: "between", label: tr("Between provinces") }]} />
      </>}
      rest={!ready ? <SectionsNote /> : <>
        {replay.at !== null && tab !== "outages" && <p className="mb-5 border-l-4 border-sun pl-3 text-sm">{tr("This panel tells the present; only the map shows the past hour.")}</p>}
        <View report={report} replay={replay} />
        <p className="mt-8 flex flex-wrap gap-x-5 border-t border-grid pt-2 text-sm [&_a]:inline-flex [&_a]:min-h-11 [&_a]:items-center [&_a]:underline [&_a]:decoration-ink/30 [&_a]:underline-offset-4">
          <a href={statusPage()}>{tr("Network status, a page to share")}</a>
          <a href={`/api/v1/incidents.atom?${params.area ? `area=${encodeURIComponent(params.area)}&` : ""}lang=${language()}`}>{tr("Atom feed of outages")}</a>
        </p>
      </>}
      foot={<Week fold report={report} replay={replay} />} />
  );
}
