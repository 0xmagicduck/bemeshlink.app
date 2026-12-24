// The map key: the states drawn, then what the drawn layers mean. On a phone one line at the foot of the
// map. No count: every mark is drawn, the pages count the followed repeaters, and the two would disagree.
import { LETTER, coverageClasses, layerOn } from "@/lib/engines/atlas";
import { CoverageSwatch } from "@/design/CoverageSwatch";
import { cn } from "@/design/cn";
import { pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { REACH_STEPS } from "@/views/incidents/reach";
import { stateOf, tally, tallyText, type Repeater } from "@/lib/relays";
import { STATUSES, statusOf } from "@/lib/status";
import type { Report } from "@/lib/report";
import { StatusMark } from "@/design/StatusMark";

type State = { view: string; mode: string; params: Record<string, string> };

const Line = ({ status, children }: { status: string; children: React.ReactNode }) => (
  <li className="flex min-h-5 items-center gap-2"><StatusMark status={status} size={13} decorative /><span>{children}</span></li>
);

/** `codes`: the hour the map replays (AtlasHandle.at); the key then shows the states of that hour. */
export function AtlasLegend({ report, state, ripples, raised = false, codes = null }: { report: Report; state: State; ripples: boolean; raised?: boolean; codes?: Record<string, string> | null }) {
  const seen = new Set<string>();
  for (const n of report.nodes) {
    const status = codes ? LETTER[codes[n.pk]?.toUpperCase()] : stateOf(n as Repeater).status;
    if (n.region && status && status !== "retired") seen.add(status);
  }
  const statuses = STATUSES.filter((s) => seen.has(s));
  const coverage = layerOn("cov", state) && (report as { coverage?: { ok?: boolean } }).coverage?.ok;
  const tested = layerOn("measured", state) && !!(report as { evidence_layers?: { measured?: { cells?: { rows?: unknown[] } } } }).evidence_layers?.measured?.cells?.rows?.length;
  const links = layerOn("links", state), fragile = layerOn("fragile", state), ringed = state.view === "incidents" && state.params.tab === "stuck";
  const note = "grid grid-cols-[30px_minmax(0,1fr)] items-center gap-2 py-0.5 leading-tight text-ink-2";
  const short: [string[], string][] = [[["up"], tr("Up")], [["uncertain"], tr("Uncertain")], [["likely-down", "down"], tr("Down")]];
  const classes = coverageClasses().map(([from, ink, opacity, label]) => ({ from, label, swatch: <CoverageSwatch key={from} ink={ink} opacity={opacity} /> }));
  // where there is no room for the sentences: a phone, and home beside its panel
  const brief = !coverage ? [] : [[<>{classes[0].swatch}{classes[1].swatch}</>, tr("Mostly works")], [classes[2].swatch, tr("Often fails")], ...(tested ? [[<i className="atlas-key-tested bg-ink" />, tr("Tested")]] : [])]
    .map(([mark, label], i) => <span key={i} className="flex items-center gap-1.5 leading-tight">{mark}{label}</span>);
  if (!statuses.length) return null;
  // between provinces the map is a figure of its own (views/incidents/Between.tsx): what arrives, not what is up
  if (state.view === "incidents" && state.params.tab === "between" && !codes) {
    const from = [...REACH_STEPS, 0], steps = from.map((v, i) => [`var(--score-${i + 1})`, i === 0 ? tr`${pct(v)} or more` : i === 3 ? tr`under ${pct(from[2])}` : `${pct(v)} – ${pct(from[i - 1])}`]);
    return (
      <div role="group" aria-label={tr("Map key")} data-atlas-cover className="absolute right-3 bottom-[calc(var(--atlas-foot,0px)+max(2rem,var(--bubble,0px)+1rem))] z-[2] rounded border border-[var(--rule-2)] bg-[var(--paper)] px-3 py-2 text-xs max-lg:inset-x-0 max-lg:bottom-0 max-lg:rounded-none max-lg:border-x-0 max-lg:border-b-0 max-lg:px-4">
        <p className="mb-1 font-semibold max-lg:sr-only">{tr("Messages that arrive")}</p>
        <ul className="flex flex-wrap gap-x-3 gap-y-1 lg:grid">
          {steps.map(([fill, label]) => <li key={fill} className="flex items-center gap-1.5"><i aria-hidden className="size-3 border border-[var(--rule-2)]" style={{ background: fill }} />{label}</li>)}
          <li className="flex items-center gap-1.5"><i aria-hidden className="hatch size-3 border border-[var(--rule-2)]" />{tr("Not measured")}</li>
        </ul>
      </div>
    );
  }
  return (
    <>
      {!codes && <p className="sr-only">{tallyText(tally(report.nodes as Repeater[]))}</p>}
      <ul aria-hidden data-atlas-cover className="absolute inset-x-0 bottom-0 z-[2] flex min-h-11 flex-wrap items-center justify-between gap-x-3 border-t border-[var(--rule-2)] bg-page px-4 text-xs max-[359px]:gap-1.5 max-[359px]:px-2 lg:hidden">
        {short.filter(([states]) => states.some((s) => seen.has(s))).map(([states, label]) => (
          <li key={label} className="flex items-center gap-1.5">
            {states.filter((s) => seen.has(s)).map((s) => <StatusMark key={s} status={s} size={13} decorative />)}
            <span className="leading-tight text-ink-2">{label}</span>
          </li>
        ))}
        {(fragile || ringed) && <li className="flex items-center gap-1.5"><i className="atlas-key-cut shrink-0" /><span className="leading-tight text-ink-2">{ringed ? tr("In the list") : tr("Cuts off others")}</span></li>}
        {coverage && <li className="flex w-full justify-between gap-1.5 text-ink-2">{brief}</li>}
      </ul>
      <div role="group" aria-label={tr("Map key")} data-atlas-cover
        className="absolute right-3 bottom-[calc(var(--atlas-foot,0px)+max(2rem,var(--bubble,0px)+1rem))] z-[2] max-w-[17rem] rounded border border-[var(--rule-2)] bg-[var(--paper)] px-3 py-2 text-xs max-lg:hidden">
        <ul>
          {statuses.filter((s) => s !== "down" && s !== "likely-down").map((s) => <Line key={s} status={s}>{statusOf(s).label}</Line>)}
          {/* one count, two marks: "22 down, 4 of them likely" */}
          {(seen.has("down") || seen.has("likely-down")) && (
            <li><span className="flex min-h-5 items-center">{tr("Down")}</span>
              <ul className="ml-1 border-l border-[var(--rule-2)] pl-2">{seen.has("down") && <Line status="down">{tr("Certain")}</Line>}{seen.has("likely-down") && <Line status="likely-down">{tr("Likely")}</Line>}</ul></li>
          )}
          {ringed && <li className="flex min-h-5 items-center gap-2"><i className="atlas-key-cut" />{tr("Repeater in the list")}</li>}
        </ul>
        {coverage && state.view !== "map" && <div className="mt-2 grid max-w-28 gap-1 border-t border-[var(--rule)] pt-2 text-ink-2 min-[90rem]:hidden">{brief}</div>}
        {(ripples || coverage || tested || links || fragile || raised) && (
          <ul className={cn("mt-2 border-t border-[var(--rule)] pt-2", state.view !== "map" && "max-[90rem]:hidden")}>
            {ripples && <li className={note}><i className="atlas-key-ripple" /><span>{tr("Ripples: relays in the last hour, faster when busier")}</span></li>}
            {raised && !codes && <li className={note}><i className="atlas-key-column" /><span>{tr("Column: relays in the last 24 hours, taller when busier")}</span></li>}
            {coverage && (
              <>
                <li>{tr("Handheld in the street, as calculated")}</li>
                {classes.map(({ from, label, swatch }) => <li key={from} className={note}>{swatch}<span>{label} · ≥ {pct(from)}</span></li>)}
              </>
            )}
            {tested && (
              <li className={note}>
                <span aria-hidden className="flex justify-center gap-1"><i className="atlas-key-tested bg-ink" /><i className="atlas-key-tested bg-page" /></span>
                <span>{tr("Tested in the street: got through, failed. No square: only calculated.")}</span>
              </li>
            )}
            {links && <li className={note}><i className="atlas-key-link" /><span>{tr("Link seen in packet paths")}</span></li>}
            {fragile && (
              <>
                <li className={note}><i className="atlas-key-link bridge" /><span>{tr("Bridge: the only link holding part of the mesh")}</span></li>
                <li className={note}><i className="atlas-key-cut" /><span>{tr("Repeater whose failure cuts off part of the mesh")}</span></li>
              </>
            )}
          </ul>
        )}
      </div>
    </>
  );
}
