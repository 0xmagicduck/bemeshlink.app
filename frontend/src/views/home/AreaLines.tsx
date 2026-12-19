// Where the repeaters are, one level below the area the site covers (the three regions for
// Belgium): the country-wide figures hide that most of the mesh lives in a few places.
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { placeName, type Report } from "@/lib/report";

type Area = { code: string; up: number; in_service: number; [key: string]: unknown };

export function AreaLines({ report }: { report: Report }) {
  const areas = (report.summary?.areas || []) as Area[];
  if (areas.length < 2) return null;
  const most = Math.max(1, ...areas.map((a) => a.in_service));
  const scores = (report.areas || {}) as Record<string, { value?: number | null }>;
  return (
    <table className="w-full min-w-[16rem] text-sm">
      <caption className="pb-1 text-left text-xs font-semibold text-ink-2">
        {report.meta.region.code === "be" ? tr("Repeaters up by region") : tr("Repeaters up by province")}
      </caption>
      <thead className="sr-only">
        <tr><td /><td /><th scope="col">{tr("Up")}</th><th scope="col">{tr("Health score")}</th></tr>
      </thead>
      <tbody>
        {areas.map((a) => {
          const score = scores[a.code]?.value;
          return (
            <tr key={a.code} className="h-7">
              <th scope="row" className="pr-3 text-left font-normal">{placeName(a)}</th>
              <td className="w-full pr-3">
                <span aria-hidden className="block h-1.5 bg-[var(--rule)]" style={{ width: `${(100 * a.in_service) / most}%` }}>
                  <span className="block h-full bg-ink" style={{ width: `${(100 * a.up) / Math.max(1, a.in_service)}%` }} />
                </span>
              </td>
              <td className="whitespace-nowrap pr-3 text-right tabular-nums">{fmt(a.up, 0)}<small className="text-ink-2">/ {fmt(a.in_service, 0)}</small></td>
              <td className="text-right tabular-nums">
                {score == null ? null : (
                  <a href={`#regions?area=${encodeURIComponent(a.code)}`} title={tr("Health score")}
                    className="font-semibold underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{fmt(score, 0)}</a>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
