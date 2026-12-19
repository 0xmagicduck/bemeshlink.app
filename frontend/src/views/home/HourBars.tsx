// Relays per hour over the report window (traffic.series.region_relays); the last bar is now.
import { scaleBand, scaleLinear } from "@visx/scale";
import { Bar } from "@visx/shape";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";

const W = 192, H = 28;

export function HourBars({ series }: { series: number[] }) {
  if (series.length < 2) return null;
  const peak = Math.max(1, ...series);
  const x = scaleBand({ domain: series.map((_, i) => i), range: [0, W], padding: 0.2 });
  const y = scaleLinear({ domain: [0, peak], range: [0, H] });
  return (
    <figure className="mt-2 w-[12rem]">
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img"
        aria-label={tr`Relays per hour over the last ${series.length} hours, peak ${fmt(peak, 0)}`}>
        {series.map((v, i) => (
          <Bar key={i} x={x(i)} width={x.bandwidth()} y={H - y(v)} height={y(v)}
            className={i === series.length - 1 ? "fill-ink" : "fill-ink-2/45"} />
        ))}
      </svg>
      <figcaption className="mt-1 flex justify-between gap-2 whitespace-nowrap text-[0.6875rem] text-ink-2">
        <span>{tr`${series.length} h ago`}</span><span>{tr`peak ${fmt(peak, 0)} / h`}</span><span>{tr("now")}</span>
      </figcaption>
    </figure>
  );
}
