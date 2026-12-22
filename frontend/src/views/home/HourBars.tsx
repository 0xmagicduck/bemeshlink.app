// Relays per hour over the report window, whole hours only (lib/hours.ts); a dash marks what the same hour
// usually carries, where enough previous days are known.
import { scaleBand, scaleLinear } from "@visx/scale";
import { Bar } from "@visx/shape";
import { fmt } from "@/lib/format";
import { hourly } from "@/lib/hours";
import { locale, tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";

const W = 192, H = 28;
const hour = (ts: number) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });

export function HourBars({ report }: { report: Report }) {
  const t = report.traffic as { series?: { region_relays?: number[] }; baseline_region_relays?: (number | null)[] | null } | undefined;
  const { whole: hours, cutWhole } = hourly(report);
  const series = cutWhole(t?.series?.region_relays) as number[], usual = cutWhole(t?.baseline_region_relays);
  if (hours.length < 2 || series.length !== hours.length) return null;
  const peak = Math.max(1, ...series);
  const x = scaleBand({ domain: series.map((_, i) => i), range: [0, W], padding: 0.2 });
  const y = scaleLinear({ domain: [0, Math.max(peak, ...usual.map((v) => v ?? 0))], range: [0, H] });
  return (
    <figure className="mt-2 w-[12rem]">
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img"
        aria-label={tr`Relays per hour over the last ${series.length} hours, peak ${fmt(peak, 0)}`}>
        {series.map((v, i) => (
          <Bar key={i} x={x(i)} width={x.bandwidth()} y={H - y(v)} height={y(v)}
            className={i === series.length - 1 ? "fill-ink" : "fill-ink-2/45"} />
        ))}
        {usual.map((v, i) => v !== null && (
          <line key={i} x1={x(i)! - 1} x2={x(i)! + x.bandwidth() + 1} y1={H - y(v)} y2={H - y(v)} className="stroke-ink-2" strokeWidth={1} />
        ))}
      </svg>
      <figcaption className="mt-1 flex justify-between gap-2 whitespace-nowrap text-[0.6875rem] text-ink-2">
        <span>{hour(hours[0])}</span><span>{tr`peak ${fmt(peak, 0)} / h`}</span><span>{hour(hours[hours.length - 1])}</span>
      </figcaption>
    </figure>
  );
}
