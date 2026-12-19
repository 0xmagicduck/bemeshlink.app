// The band of figures at the foot of the map: repeaters up, people covered, relays in the last
// hour, then the regions and the radio settings. The figures are the ones render.py painted first.
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { Figure } from "@/design/Figure";
import { AreaLines } from "./AreaLines";
import { HourBars } from "./HourBars";

const whole = (n: number) => fmt(n, 0);

function Readout({ label, note, children }: { label: string; note: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0 max-lg:flex max-lg:flex-wrap max-lg:items-baseline max-lg:justify-between max-lg:gap-x-4 max-lg:border-b max-lg:border-grid max-lg:py-3">
      <dt className="text-xs font-semibold text-ink-2">{label}</dt>
      <dd className="type-title text-xl leading-tight lg:mt-1">{children}</dd>
      {note && <dd className="text-xs text-ink-2 max-lg:basis-full">{note}</dd>}
    </div>
  );
}

export function FigureBand({ report }: { report: Report }) {
  const s = report.summary;
  const people = s?.coverage_people != null;
  const down = Number(s?.repeaters_down || 0), uncertain = Number(s?.repeaters_uncertain || 0);
  const preset = (report.meta as { radio?: { preset?: Record<string, number> } }).radio?.preset;
  const series = ((report as { traffic?: { series?: { region_relays?: number[] } } }).traffic?.series?.region_relays) || [];
  return (
    <section aria-label={tr("Key figures")} className="flex gap-x-10 gap-y-4 max-lg:flex-col lg:flex-wrap lg:items-start">
      <dl className="grid gap-x-6 lg:shrink-0 lg:grid-cols-[repeat(3,auto)] xl:gap-x-10">
        <Readout label={tr("Repeaters in service")}
          note={!s ? "" : down ? tr`${down} probably down, ${uncertain} quieter than usual` : uncertain ? tr`${uncertain} quieter than usual` : tr("All the others work normally")}>
          <Figure value={s?.repeaters_up} format={whole} data-testid="home-figure" />
          <small className="ml-1 text-sm font-normal text-ink-2">/ <Figure value={s?.repeaters_in_service} format={whole} data-testid="home-figure" /></small>
        </Readout>
        <Readout label={people || !s ? tr("Residents covered") : tr("Estimated coverage")}
          note={!s ? "" : people ? tr`${pct(s.coverage_share)} of the area, for a handheld in the street` : tr("For a handheld radio at street level")}>
          <Figure value={people ? s?.coverage_people : s?.coverage_share} format={(v) => pct(v)} data-testid="home-figure" />
        </Readout>
        <Readout label={tr("Relays in the last hour")} note={s ? tr("By the repeaters of the mesh") : ""}>
          <Figure value={s?.relays_1h} format={whole} data-testid="home-figure" />
          <HourBars series={series} />
        </Readout>
      </dl>
      <div className="min-w-0 lg:max-w-[24rem] lg:min-w-[16rem] lg:flex-1 lg:max-xl:hidden"><AreaLines report={report} /></div>
      {preset && (
        <dl className="grid shrink-0 grid-cols-[auto_auto] gap-x-3 text-xs max-2xl:hidden">
          {([
            [tr("Frequency"), `${fmt(preset.mhz, 3)} MHz`], [tr("Bandwidth"), `${fmt(preset.bw_khz, 1)} kHz`],
            [tr("Spreading factor"), `SF${preset.sf}`], [tr("Coding rate"), `CR${preset.cr}`], [tr("Window"), `${fmt(report.meta.window_h, 0)} h`],
          ] as const).map(([k, v]) => (
            <div key={k} className="contents"><dt className="text-ink-2">{k}</dt><dd className="tabular-nums">{v}</dd></div>
          ))}
        </dl>
      )}
    </section>
  );
}
