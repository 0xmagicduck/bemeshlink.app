// « Can I connect here? »: reachAt (models.js) runs on the report's own radio model and terrain. The
// position stays in this browser: it is neither sent anywhere nor written into the address.
import { useEffect, useMemo, useRef, useState } from "react";
import { reachAt, reachContext } from "@/lib/logic/models.js";
import { fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { nameOf, type Report } from "@/lib/report";
import { areaName } from "@/lib/relays";
import { cities } from "@/lib/engines/atlas.js";
import { useRoute } from "@/app/route";
import { Button } from "@/design/ui/button";
import { cn } from "@/design/cn";
import { HAS_SUPPORT, usePart, useSections } from "@/lib/page";
import { SectionsNote } from "@/design/SectionsNote";
import { Note } from "@/design/States";
import { supportPage } from "@/views/support/threads";
import { useAtlas } from "./Atlas";

export type Model = { devices: Record<string, { db: number }>; nodes: { pk: string; lat: number; lon: number }[] };
type Best = { pk: string; p: number; km: number; dir: string };
export type Result = {
  p: number; km: number; best: Best[]; byDevice: Record<string, number>; advice: string;
  clutter?: { cover: number; height: number } | null; offsetDb: Record<string, number>;
};

const deviceLabel = (k: string) => ({ street: tr("In the street"), window: tr("At a window"), roof: tr("On the roof") } as Record<string, string>)[k] || k;
const towards = (d: string) => ({
  N: tr("to the north"), NE: tr("to the north-east"), E: tr("to the east"), SE: tr("to the south-east"),
  S: tr("to the south"), SW: tr("to the south-west"), W: tr("to the west"), NW: tr("to the north-west"),
} as Record<string, string>)[d] || d;
export const adviceText = (k: string) => ({
  street_good: tr("A handheld radio should work here, even in the street."),
  street_likely: tr("A handheld radio should usually work here. Indoors or behind tall buildings, move to a window."),
  window: tr("In the street it is uncertain. At a window or on a balcony facing the repeaters below, it should work."),
  roof: tr("A handheld is unlikely to connect here. An antenna on the roof or at a high window should reach the mesh."),
  repeater: tr("Even with a roof antenna the mesh is out of reach here. A repeater nearby would help."),
} as Record<string, string>)[k] || "";
export const verdict = (p: number) => (p >= 0.8 ? tr("Very likely") : p >= 0.5 ? tr("Likely") : p >= 0.2 ? tr("Possible, not reliable") : tr("Unlikely"));

// even-odd over the region's rings, as the relief draws them
function inOutline(rings: [number, number][][], lat: number, lon: number) {
  let odd = false;
  for (const ring of rings) for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [yi, xi] = ring[i], [yj, xj] = ring[j];
    if ((yi > lat) !== (yj > lat) && lon < xi + ((lat - yi) * (xj - xi)) / (yj - yi)) odd = !odd;
  }
  return odd;
}

/** Whether a point, `km` from the region's centre, is off the map this report covers. */
export function outsideRegion(report: Report, point: [number, number], km: number) {
  const region = report.meta.region as { outline?: [number, number][][]; radius_km?: number };
  return region.outline ? !inOutline(region.outline, ...point) : km > (region.radius_km || 0) + 3;
}

// `place`: the index of a town in cities(), "me" for the position, "" for a point of the map
// the last point checked, kept while the page lives: coming back to the map shows it again
let last: { point: [number, number]; device: string; place: string } | null = null;

export function ReachCard({ report, focus }: { report: Report; focus: boolean }) {
  const { openNode } = useRoute();
  const atlas = useAtlas();
  const inPage = useSections(), beside = usePart("reach"), sections = inPage === "ready" ? beside : inPage;   // the model follows the app in the page, the terrain and the buildings are a file
  const model = useMemo(() => sections === "ready" ? reachContext((report as { planner?: unknown }).planner, (report as { coverage?: unknown }).coverage) as Model | null : null, [report, sections]);
  const [device, setDevice] = useState(last?.device || "street");
  const [shown, setShown] = useState<{ point: [number, number]; r: Result; place: string } | null>(null);
  const [said, setMessage] = useState("");
  const message = said || (model ? "" : tr("The radio model is not available in this snapshot, so this check is off."));
  const locate = useRef<HTMLButtonElement>(null);

  function check(lat: number, lon: number, dev = device, place = "") {
    if (!model) return;
    const r = reachAt(model, lat, lon, dev) as Result;
    last = { point: [lat, lon], device: dev, place };
    setShown({ point: [lat, lon], r, place });
    const where = new Map(model.nodes.map((n) => [n.pk, n]));
    atlas?.atlas()?.reach({ point: [lat, lon], p: r.p, label: verdict(r.p),
      best: r.best.filter((b) => where.has(b.pk)).map((b) => ({ p: b.p, lat: where.get(b.pk)!.lat, lon: where.get(b.pk)!.lon })) });
  }
  const checkRef = useRef(check);
  checkRef.current = check;

  // a click on the empty map checks that point; the pin leaves with the view
  useEffect(() => {
    if (!atlas || !model) return;
    atlas.onPoint.current = (lat, lon) => checkRef.current(lat, lon);
    if (last) checkRef.current(...last.point, last.device, last.place);
    return () => { atlas.onPoint.current = null; atlas.atlas()?.reach(null); };
  }, [atlas, model]);

  // #map?reach=1 (home's « Can I connect here? ») lands on the position button, once
  useEffect(() => {
    if (!focus || !locate.current) return;
    locate.current.focus({ preventScroll: true });
    locate.current.closest("section")?.scrollIntoView?.({ block: "nearest" });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function useMyPosition() {
    if (!navigator.geolocation) { setShown(null); setMessage(tr("This browser cannot give your position. Tap the map instead.")); return; }
    setShown(null);
    setMessage(tr("Looking for your position…"));
    navigator.geolocation.getCurrentPosition((pos) => {
      const { latitude: lat, longitude: lon } = pos.coords;
      atlas?.atlas()?.center(lat, lon, 12.5);
      check(lat, lon, device, "me");
    }, () => setMessage(tr("Your position is not available (permission refused or no signal). Tap the map instead.")),
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  }
  const pick = (dev: string) => { setDevice(dev); if (shown) check(...shown.point, dev, shown.place); };

  const r = shown?.r;
  const outside = shown && r && outsideRegion(report, shown.point, r.km);
  // the province of the point, when one more repeater there would join the mesh (planner.py)
  const site = shown && (report as { planner?: { provinces?: { area: string }[] } }).planner?.provinces?.find((p) => {
    const o = (report.areas?.[p.area] as { outline?: [number, number][][] } | undefined)?.outline; return o && inOutline(o, ...shown.point); })?.area;
  const go = (i: string) => { const c = cities()[Number(i)]; if (!i || !c) return; setMessage(""); atlas?.atlas()?.center(c.lat, c.lon, 11); check(c.lat, c.lon, device, i); };
  return (
    <section aria-labelledby="reach-title">
      <h2 id="reach-title" className="type-title text-lg">{tr("Can I connect here?")}</h2>
      <p className="mt-2 text-sm text-ink-2">
        {tr("Tap the map where you want to use a radio, or use your position: it stays in this browser.")}
      </p>
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <Button ref={locate} variant="solid" size="touch" disabled={!model} onClick={useMyPosition}>{tr("Use my position")}</Button>
        <label className="grid gap-1 text-xs font-semibold text-ink-2">
          {tr("Or a town")}
          <select value={shown && shown.place !== "me" ? shown.place : ""} disabled={!model} onChange={(e) => go(e.target.value)} className="h-11 rounded border border-ink/80 bg-surface px-2 text-sm font-normal text-ink">
            <option value="">{tr("Choose…")}</option>
            {cities().map((c, i) => <option key={c.name} value={i}>{c.name}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs font-semibold text-ink-2">
          {tr("Device")}
          <select value={device} disabled={!model} onChange={(e) => pick(e.target.value)}
            className="h-11 rounded border border-ink/80 bg-surface px-2 text-sm font-normal text-ink">
            <option value="street">{tr("Handheld in the street")}</option>
            <option value="window">{tr("At a window or on a balcony")}</option>
            <option value="roof">{tr("Antenna on the roof")}</option>
          </select>
        </label>
      </div>
      <div aria-live="polite" className="mt-4">
        {!r ? (sections === "ready" ? <p className="text-sm text-ink-2">{message}</p> : <SectionsNote part="reach" />) : (
          <div className="grid gap-3 text-sm">
            <h3 className="-mb-2 font-semibold">{cities()[Number(shown.place || NaN)]?.name ?? (shown.place ? tr("At your position") : tr("At the point chosen"))}</h3>
            <div className="flex items-center gap-3">
              <span className="type-title text-2xl leading-none tabular-nums">{pct(r.p)}</span>
              <div className="grid">
                <b>{verdict(r.p)}</b>
                <span className="text-xs text-ink-2">{deviceLabel(device)}{report.meta.region.outline ? "" : ` · ${tr`${fmt(r.km, 1)} km from the centre`}`}</span>
              </div>
            </div>
            <span aria-hidden className="block h-1.5 bg-[var(--rule)]"><span className="block h-full" style={{ width: `${Math.round(100 * r.p)}%`, background: `var(${r.p >= 0.5 ? "--green" : "--ink-2"})` }} /></span>
            <p>{adviceText(r.advice)}</p>
            {r.advice === "repeater" && <p>{site ? <a className="underline" href={`#planner?site=${site}`}>{tr`See the best site for a repeater in ${areaName(site, report.areas)}`}</a>
              : <>{tr("No site studied near this point would join the mesh with one repeater: it takes several, or a very high spot.")}{" "}
                <a className="underline" href="#join?part=repeater">{tr("How to install a repeater")}</a>{HAS_SUPPORT && <> · <a className="underline" href={supportPage("#new")}>{tr("Write to support")}</a></>}</>}</p>}
            {r.clutter && model && (
              <p className="text-xs text-ink-2">
                {tr`Around this point, buildings and trees cover ${pct(r.clutter.cover)} of the ground, ${fmt(r.clutter.height, 0)} m tall on average: ${fmtS(r.offsetDb[device], 0)} dB for this device against a rooftop node (${fmtS(model.devices[device].db, 0)} dB in a typical place).`}
              </p>
            )}
            {outside && <Note className="text-xs">{tr("This point is outside the analysed region, where repeaters are less well known: the estimate is rough.")}</Note>}
            <div role="group" aria-label={tr("Chance by device")} className="grid grid-cols-3 gap-1">
              {Object.keys(model!.devices).map((k) => (
                <button key={k} type="button" aria-pressed={k === device} onClick={() => pick(k)}
                  className={cn("grid min-h-11 rounded border px-2 py-1 text-left text-xs",
                    k === device ? "border-ink bg-ink text-page" : "border-ink/30 hover:border-ink")}>
                  <span>{deviceLabel(k)}</span><b className="text-sm tabular-nums">{pct(r.byDevice[k])}</b>
                </button>
              ))}
            </div>
            {!!r.best.length && (
              <div>
                <h3 className="text-xs font-semibold text-ink-2">{tr("Repeaters most likely to answer")}</h3>
                <ol className="mt-1 grid gap-0.5">
                  {r.best.map((b) => (
                    <li key={b.pk} className="flex flex-wrap items-baseline justify-between gap-x-3">
                      <button type="button" onClick={() => openNode(b.pk)} className="min-h-8 text-left underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{nameOf(b.pk)}</button>
                      <span className="text-xs text-ink-2 tabular-nums">{tr`${fmt(b.km, 1)} km ${towards(b.dir)}`} · {pct(b.p)}</span>
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        )}
      </div>
      <details className="mt-4 text-xs text-ink-2">
        <summary className="cursor-pointer py-1 max-lg:py-3">{tr("How it is estimated")}</summary>
        <p className="mt-1">{tr("Estimated from the radio model fitted on the region’s packets, terrain at 1 km resolution and, around Brussels, LiDAR buildings and trees every 200 m; single buildings in the path are not modelled.")}{" "}
          {tr("In street tests, high chances came out too high and low ones too low.")}{" "}
          <a className="underline" href="#method">{tr("How it works")}</a></p>
      </details>
    </section>
  );
}
