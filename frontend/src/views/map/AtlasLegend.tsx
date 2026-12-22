// The map key: the region's repeaters in service by state, then what the drawn layers mean. On a phone
// one line at the foot of the map: working, uncertain, out, each with its symbol and its count.
import { LETTER, layerOn } from "@/lib/engines/atlas";
import { cn } from "@/design/cn";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { STATUSES, statusOf } from "@/lib/status";
import type { Report } from "@/lib/report";
import { StatusMark } from "@/design/StatusMark";

type State = { view: string; mode: string; params: Record<string, string> };

/** `codes`: the hour the map replays (AtlasHandle.at); the key then counts that hour. */
export function AtlasLegend({ report, state, ripples, codes = null }: { report: Report; state: State; ripples: boolean; codes?: Record<string, string> | null }) {
  const counts: Record<string, number> = {};
  for (const n of report.nodes) {
    const status = codes ? LETTER[codes[n.pk]?.toUpperCase()] : n.status;
    if (n.region && status && status !== "retired") counts[status] = (counts[status] || 0) + 1;
  }
  const statuses = STATUSES.filter((s) => counts[s]);
  const total = statuses.reduce((a, s) => a + counts[s], 0), up = counts.up || 0;
  const coverage = layerOn("cov", state) && (report as { coverage?: { ok?: boolean } }).coverage?.ok;
  const links = layerOn("links", state), fragile = layerOn("fragile", state);
  const note = "grid grid-cols-[30px_minmax(0,1fr)] items-center gap-2 py-0.5 leading-tight text-ink-2";
  const short: [string[], string][] = [[["up"], tr("Up")], [["uncertain"], tr("Uncertain")], [["likely-down", "down"], tr("Out of service")]];
  // the home and Incidents count the followed repeaters: every known one, counted here, would contradict them
  const counted = state.view === "map";
  if (!total) return null;
  return (
    <>
      <p className="sr-only">{tr`${up} of ${total} repeaters relay normally. Open the Repeaters view for the full list.`}</p>
      <ul aria-hidden data-atlas-cover className="absolute inset-x-0 bottom-0 z-[2] flex h-11 items-center justify-between gap-3 border-t border-[var(--rule-2)] bg-page px-4 text-xs lg:hidden">
        {short.map(([states, label]) => (
          <li key={label} className="flex min-w-0 items-center gap-1.5">
            {states.filter((s) => counts[s] || states.length === 1).map((s) => <StatusMark key={s} status={s} size={13} decorative />)}
            <span className="flex min-w-0 items-baseline gap-1.5 max-[359px]:flex-col max-[359px]:gap-0 max-[359px]:leading-none">
            {counted && <b className="text-sm tabular-nums">{fmt(states.reduce((n, s) => n + (counts[s] || 0), 0), 0)}</b>}
            <span className="max-w-full truncate text-ink-2">{label}</span>
            </span>
          </li>
        ))}
      </ul>
      <div role="group" aria-label={tr("Map key")} data-atlas-cover
        className="absolute right-3 bottom-[calc(var(--atlas-foot,0px)+2rem)] z-[2] max-w-[17rem] rounded border border-[var(--rule-2)] bg-[var(--paper)] px-3 py-2 text-xs max-lg:hidden">
        <ul>
          {statuses.map((s) => (
            <li key={s} className="grid min-h-5 grid-cols-[14px_minmax(0,1fr)_auto] items-center gap-2">
              <StatusMark status={s} size={13} />
              <span aria-hidden="true">{statusOf(s).label}</span>
              {counted && <data value={counts[s]} className="text-ink-2 tabular-nums">{fmt(counts[s], 0)}</data>}
            </li>
          ))}
        </ul>
        {(ripples || coverage || links || fragile) && (
          <ul className={cn("mt-2 border-t border-[var(--rule)] pt-2", !counted && "max-[90rem]:hidden")}>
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
