// The map key: the states drawn, then what the drawn layers mean. On a phone one line at the foot of the
// map. No count: every mark is drawn, the pages count the followed repeaters, and the two would disagree.
import { LETTER, layerOn } from "@/lib/engines/atlas";
import { cn } from "@/design/cn";
import { tr } from "@/lib/i18n";
import { stateOf, tally, tallyText, type Repeater } from "@/lib/relays";
import { STATUSES, statusOf } from "@/lib/status";
import type { Report } from "@/lib/report";
import { StatusMark } from "@/design/StatusMark";

type State = { view: string; mode: string; params: Record<string, string> };

/** `codes`: the hour the map replays (AtlasHandle.at); the key then shows the states of that hour. */
export function AtlasLegend({ report, state, ripples, codes = null }: { report: Report; state: State; ripples: boolean; codes?: Record<string, string> | null }) {
  const seen = new Set<string>();
  for (const n of report.nodes) {
    const status = codes ? LETTER[codes[n.pk]?.toUpperCase()] : stateOf(n as Repeater).status;
    if (n.region && status && status !== "retired") seen.add(status);
  }
  const statuses = STATUSES.filter((s) => seen.has(s));
  const coverage = layerOn("cov", state) && (report as { coverage?: { ok?: boolean } }).coverage?.ok;
  const links = layerOn("links", state), fragile = layerOn("fragile", state);
  const note = "grid grid-cols-[30px_minmax(0,1fr)] items-center gap-2 py-0.5 leading-tight text-ink-2";
  const short: [string[], string][] = [[["up"], tr("Up")], [["uncertain"], tr("Uncertain")], [["likely-down", "down"], tr("Out of service")]];
  if (!statuses.length) return null;
  return (
    <>
      {!codes && <p className="sr-only">{tallyText(tally(report.nodes as Repeater[]))}</p>}
      <ul aria-hidden data-atlas-cover className="absolute inset-x-0 bottom-0 z-[2] flex h-11 items-center justify-between gap-3 border-t border-[var(--rule-2)] bg-page px-4 text-xs lg:hidden">
        {short.map(([states, label]) => (
          <li key={label} className="flex min-w-0 items-center gap-1.5">
            {states.filter((s) => seen.has(s) || states.length === 1).map((s) => <StatusMark key={s} status={s} size={13} decorative />)}
            <span className="truncate text-ink-2">{label}</span>
          </li>
        ))}
      </ul>
      <div role="group" aria-label={tr("Map key")} data-atlas-cover
        className="absolute right-3 bottom-[calc(var(--atlas-foot,0px)+max(2rem,var(--bubble,0px)+1rem))] z-[2] max-w-[17rem] rounded border border-[var(--rule-2)] bg-[var(--paper)] px-3 py-2 text-xs max-lg:hidden">
        <ul>
          {statuses.map((s) => (
            <li key={s} className="flex min-h-5 items-center gap-2">
              <StatusMark status={s} size={13} />
              <span aria-hidden="true">{statusOf(s).label}</span>
            </li>
          ))}
        </ul>
        {(ripples || coverage || links || fragile) && (
          <ul className={cn("mt-2 border-t border-[var(--rule)] pt-2", state.view !== "map" && "max-[90rem]:hidden")}>
            {ripples && <li className={note}><i className="atlas-key-ripple" /><span>{tr("Ripples: relays in the last hour, faster when busier")}</span></li>}
            {coverage && (
              <li className={note}>
                <span className="atlas-key-coverage" aria-hidden="true"><i /><i /><i /></span>
                <span>{tr("Handheld in the street reaches the mesh: 80%, 50%, 20%")}</span>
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
