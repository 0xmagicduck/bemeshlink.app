// The map key: the region's repeaters in service by state, then what the drawn layers mean.
import { layerOn } from "@/lib/engines/atlas";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { STATUSES, statusOf } from "@/lib/status";
import type { Report } from "@/lib/report";
import { StatusMark } from "@/design/StatusMark";

type State = { view: string; mode: string; params: Record<string, string> };

export function AtlasLegend({ report, state, ripples }: { report: Report; state: State; ripples: boolean }) {
  const counts: Record<string, number> = {};
  for (const n of report.nodes) if (n.region && n.status && n.status !== "retired") counts[n.status] = (counts[n.status] || 0) + 1;
  const statuses = STATUSES.filter((s) => counts[s]);
  const total = statuses.reduce((a, s) => a + counts[s], 0), up = counts.up || 0;
  const coverage = layerOn("cov", state) && (report as { coverage?: { ok?: boolean } }).coverage?.ok;
  const links = layerOn("links", state);
  const note = "grid grid-cols-[30px_minmax(0,1fr)] items-center gap-2 py-0.5 leading-tight text-ink-2";
  return (
    <>
      <p className="sr-only">{tr`${up} of ${total} repeaters relay normally. Open the Repeaters view for the full list.`}</p>
      {total > 0 && (
        <div role="group" aria-label={tr("Map key")} data-atlas-cover
          className="absolute right-3 bottom-[calc(var(--atlas-foot,0px)+2rem)] z-[2] max-w-[300px] border border-[var(--rule-2)] bg-[var(--paper)] px-3 py-2 text-xs max-lg:hidden">
          <ul>
            {statuses.map((s) => (
              <li key={s} className="grid min-h-5 grid-cols-[14px_minmax(0,1fr)_auto] items-center gap-2">
                <StatusMark status={s} size={13} />
                <span aria-hidden="true">{statusOf(s).label}</span>
                <data value={counts[s]} className="font-key text-ink-2">{fmt(counts[s], 0)}</data>
              </li>
            ))}
          </ul>
          {(ripples || coverage || links) && (
            <ul className="mt-2 border-t border-[var(--rule)] pt-2">
              {ripples && <li className={note}><i className="atlas-key-ripple" /><span>{tr("Ripples: relays in the last hour, faster when busier")}</span></li>}
              {coverage && (
                <li className={note}>
                  <span className="atlas-key-coverage" aria-hidden="true"><i /><i /><i /></span>
                  <span>{tr("Handheld in the street reaches the mesh: 80%, 50%, 20%")}</span>
                </li>
              )}
              {links && (
                <>
                  <li className={note}><i className="atlas-key-link" /><span>{tr("Link seen in packet paths")}</span></li>
                  <li className={note}><i className="atlas-key-link bridge" /><span>{tr("Bridge: the only link holding part of the mesh")}</span></li>
                </>
              )}
            </ul>
          )}
        </div>
      )}
    </>
  );
}
