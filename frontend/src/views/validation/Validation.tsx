// Model validation: what each model is worth, checked on facts it had not seen, then in parts of their own
// the coverage map against later wardriving probes, the links measured one by one (delivery, margins) and
// the flood airtime accounting. Lists are the report's first 200 rows.
import type { ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { compact, fmt, fmtS, pct, pctS } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { nameOf, type Report } from "@/lib/report";
import { DataTable, type Column } from "@/design/DataTable";
import { Section, ViewPage } from "@/design/ViewPage";
import { Fold, Parts, usePart } from "@/design/Parts";
import { hashFor } from "@/app/route";
import { TipRow } from "@/design/Tip";
import { Reliability } from "@/design/charts/Reliability";
import { calibrationError } from "@/views/radio/charts";

type Bin = { bin: [number, number]; n: number; n_effective: number; predicted: number; observed: number; ci95: [number, number] };
type Score = { n: number; n_effective: number; brier: number | null; log_loss: number | null; auc: number | null; ece: number | null; skill?: number | null; reliability: Bin[] };
type ValidationData = {
  ok: boolean; reason?: string | null; overall: Score; by_device: Record<"street" | "window" | "roof", Score>;
  by_distance: (Score & { km: [number, number | null] })[]; campaigns: (Score & { day: string })[];
  heard_24h?: { ok: boolean; reason?: string | null; days?: number; forecast?: Score };
};
type Link = { tx: string; rx: string };
type Delivery = { links?: (Link & { attempts: number; pdr: number; ci95: number[]; kind?: "relay" | "observer"; predicted?: number | null })[]; never_decoded?: number; silent_min_p?: number; emitters?: { tx: string; pdr: number; receivers: number; redundancy_receivers: number }[] };
type Margins = { threshold_db?: number; links?: (Link & { median_db: number; p10_db: number; n: number })[] };
type Airtime = { floods?: number; total_s?: number; mean_flood_s?: number; relay_share?: number | null; subband?: string; repeaters?: { pk: string; subband: string; duty_1h: number; duty_window: number }[] };

const SHOWN = 200;   // render.py: dashboard_view caps these lists at 200 rows
const cap = "text-xs text-ink-2";
const FEW = 30;      // effective pings under which a skill is noise, whatever its sign
const Missing = () => <p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p>;
const dB = (v?: number) => fmt(v, 1).replace("-", "−") + " dB";
const interval = (ci: number[]) => ci.map((x) => pct(x, 1)).join("–");
const link = (l: Link) => `${nameOf(l.tx)} → ${nameOf(l.rx)}`;

const skillText = (m: Score) => (m.skill == null ? "—" : m.n_effective < FEW ? <span className="text-ink-2">{tr("too few pings")}</span> : pctS(m.skill));

function scoreTable(label: string, rows: [string, Score][]) {
  const known = rows.some(([, m]) => m.skill !== undefined);
  const columns: Column<[string, Score]>[] = [
    { key: "label", name: tr("Campaign / posture"), cell: ([l]) => l, value: ([l]) => l },
    { key: "n", name: tr("Pings"), num: true, cell: ([, m]) => String(m.n), value: ([, m]) => m.n },
    { key: "eff", name: tr("Effective pings"), num: true, cell: ([, m]) => fmt(m.n_effective, 1), value: ([, m]) => m.n_effective },
    // against always answering the average: the one score that reads without knowing the others
    ...(known ? [{ key: "skill", name: tr("Gain on a constant guess"), num: true, value: ([, m]: [string, Score]) => m.skill ?? null, cell: ([, m]: [string, Score]) => skillText(m) }] : []),
    ...(["brier", "log_loss", "auc", "ece"] as const).map((k, i): Column<[string, Score]> => ({
      key: k, name: ["Brier", "Log-loss", "AUC", "ECE"][i], num: true,
      cell: ([, m]) => (m[k] == null ? "—" : fmt(m[k], 3)), value: ([, m]) => m[k],
    })),
  ];
  return <DataTable label={label} columns={columns} data={rows} rowKey={([l]) => l} />;
}

const dots = (bins: Bin[], cases: string) => bins.map((b) => ({ ...b, tip: <><TipRow k={cases} v={b.n} /><TipRow k={tr("95% interval")} v={interval(b.ci95)} /></> }));
const binColumns = (cases: string): Column<Bin>[] => [
  { key: "bin", name: tr("Predicted"), cell: (b) => `${pct(b.bin[0])}–${pct(b.bin[1])}`, value: (b) => b.bin[0] },
  { key: "observed", name: tr("Observed"), num: true, cell: (b) => pct(b.observed) },
  { key: "n", name: cases, num: true },
  { key: "n_effective", name: tr("Effective pings"), num: true, cell: (b) => fmt(b.n_effective, 1) },
  { key: "ci95", name: tr("95% interval"), num: true, cell: (b) => interval(b.ci95), value: (b) => b.ci95[0] },
];

type Served = Record<string, { on: boolean; since: number; gain: number | null; se: number | null }>;

/** What wardriving has switched on in the coverage map that is served, and on what measured gain. */
function ServedList({ served }: { served?: Served }) {
  if (!served || !Object.keys(served).length) return null;
  const label: Record<string, string> = { shift: tr("Offset learned from pings"), learned: tr("Learned layer"), field: tr("Local correction around the pings") };
  type Row = [string, Served[string]];
  const columns: Column<Row>[] = [
    { key: "what", name: tr("Correction"), cell: ([k]) => label[k] || k, value: ([k]) => label[k] || k },
    { key: "on", name: tr("State"), cell: ([, s]) => (s.on ? tr("applied") : tr("not applied")), value: ([, s]) => +s.on },
    { key: "since", name: tr("Since"), num: true, cell: ([, s]) => new Date(s.since * 1000).toLocaleDateString(locale(), { day: "numeric", month: "short" }), value: ([, s]) => s.since },
    { key: "gain", name: tr("Gain per ping"), num: true, cell: ([, s]) => (s.gain == null ? "—" : fmtS(s.gain, 3) + (s.se == null ? "" : ` ±${fmt(1.96 * s.se, 3)}`)), value: ([, s]) => s.gain,
      title: tr("Log loss saved on pings the correction had not seen, with its 95% interval") },
  ];
  return <Section sub title={tr("Corrections in the map served")}><DataTable label={tr("Corrections in the map served")} columns={columns} data={Object.entries(served)} rowKey={([k]) => k} /></Section>;
}

function Coverage({ v }: { v?: ValidationData }) {
  if (!v) return <p className="text-sm text-ink-2">{tr("Validation unavailable in this snapshot.")}</p>;
  const bins = v.overall.reliability;
  return (
    <div className="grid gap-4">
      <p className={cap}>{tr("Only probes sent after the frozen coverage map was computed are scored. Campaigns are UTC days; empty postures have no measured validation.")}</p>
      {v.overall.n > 0 && <>
        {scoreTable(tr("Prospective scores"), [[tr("All prospective probes"), v.overall], [tr("Street"), v.by_device.street], [tr("Window"), v.by_device.window],
          [tr("Roof"), v.by_device.roof], ...v.campaigns.map((c): [string, Score] => [c.day, c])])}
        {bins.length > 0 && <Section sub title={tr("Reliability and sample sizes")}>
          <Reliability dots={dots(bins, tr("Pings"))} />
          <DataTable label={tr("Reliability and sample sizes")} columns={binColumns(tr("Pings"))} data={bins} rowKey={(b) => String(b.bin[0])} />
        </Section>}
        <Section sub title={tr("Distance to nearest main-mesh repeater")}>
          {scoreTable(tr("Distance to nearest main-mesh repeater"), v.by_distance.map((m): [string, Score] => [m.km[1] == null ? `${m.km[0]}+ km` : `${m.km[0]}–${m.km[1]} km`, m]))}
        </Section>
        <p className={cap}>{tr("Grid probabilities are spatially quantized. Counts are deduplicated by contributor, 100 m square and UTC day. Confidence intervals are descriptive; nearby probes can remain correlated.")}</p>
      </>}
    </div>
  );
}

const waiting = (v: ValidationData) => (v.reason === "no-frozen-grid" ? tr("No coverage map is available to freeze yet.") : tr("Waiting for future wardriving probes. No accuracy claim is available yet."));

const gain = (skill: number) => (skill > 0 ? tr`${pct(skill)} less error than a constant guess` : tr("no better than a constant guess"));

type Evidence = { key: string; claim: string; verdict: ReactNode; on: string; href: string | null };

/** Every model this dashboard leans on, with the test it was put to: a missing test is said, never skipped. */
function evidence(report: Report): Evidence[] {
  const v = report.validation as ValidationData | undefined, f = v?.heard_24h;
  const hop = (report.quality as { validation?: { ok: boolean; hops: number; accuracy_map: number } } | undefined)?.validation;
  const off = calibrationError((report.radio as { calibration?: Parameters<typeof calibrationError>[0] } | undefined)?.calibration);
  const none = <span className="text-ink-2">{tr("not checked yet")}</span>;
  return [
    { key: "heard", claim: tr("Will this repeater be heard in the next 24 hours?"), href: null,
      verdict: f?.ok && f.forecast?.skill != null ? gain(f.forecast.skill) : none,
      on: f?.ok && f.forecast ? tr`${fmt(f.forecast.n, 0)} forecasts over ${f.days ?? "—"} days` : "—" },
    { key: "hops", claim: tr("Which repeater relayed this packet?"), href: hashFor("quality", {}),
      verdict: hop?.ok ? tr`${pct(hop.accuracy_map)} right` : none, on: hop?.ok ? tr`${fmt(hop.hops, 0)} hops whose repeater is known` : "—" },
    { key: "links", claim: tr("Will a packet get through this link?"), href: hashFor("radio", { part: "model" }),
      verdict: off ? tr`${fmt(off.points, 0)} points off on average` : none, on: off ? tr`${compact(off.attempts)} attempts between nodes in reach` : "—" },
    { key: "coverage", claim: tr("Is there coverage in this street?"), href: hashFor("validation", { part: "coverage" }),
      verdict: v?.overall.skill == null ? none : v.overall.n_effective < FEW ? skillText(v.overall) : gain(v.overall.skill),
      on: v?.overall.n ? tr`${v.overall.n} pings sent after the map` : "—" },
  ];
}

function Summary({ report }: { report: Report }) {
  const f = (report.validation as ValidationData | undefined)?.heard_24h;
  const columns: Column<Evidence>[] = [
    { key: "claim", name: tr("Question"), cell: (e) => (e.href ? <a className="underline underline-offset-2" href={e.href}>{e.claim}</a> : e.claim) },
    { key: "verdict", name: tr("Result"), cell: (e) => <b className="font-semibold">{e.verdict}</b>, value: () => null },
    { key: "on", name: tr("Checked on"), cell: (e) => e.on },
  ];
  return (
    <>
      <Section title={tr("What each model is worth")}><DataTable label={tr("What each model is worth")} columns={columns} data={evidence(report)} rowKey={(e) => e.key} /></Section>
      {f?.ok && f.forecast && f.forecast.reliability.length > 0 && (
        <Section title={tr("Heard in the next 24 hours: forecast against fact")}>
          <p className={cap}>{tr("Each day the forecast is frozen, then compared with what was heard the day after. On the dashed line, a repeater given 70% is heard 7 times in 10.")}</p>
          <Reliability dots={dots(f.forecast.reliability, tr("Forecasts"))} />
          <Fold summary={tr("Values")}>
            <DataTable label={tr("Heard in the next 24 hours: forecast against fact")} columns={binColumns(tr("Forecasts")).filter((c) => c.key !== "n_effective")} data={f.forecast.reliability} rowKey={(b) => String(b.bin[0])} />
          </Fold>
        </Section>
      )}
    </>
  );
}

function DeliveryPart({ dl }: { dl?: Delivery }) {
  if (!dl) return <Missing />;
  type L = NonNullable<Delivery["links"]>[number];
  type E = NonNullable<Delivery["emitters"]>[number];
  const links: Column<L>[] = [
    { key: "link", name: tr("Link"), cell: link, value: link },
    { key: "attempts", name: tr("Attempts"), num: true },
    { key: "pdr", name: "PDR", num: true, cell: (l) => pct(l.pdr) },
    { key: "ci95", name: tr("95% interval"), num: true, cell: (l) => interval(l.ci95), value: (l) => l.ci95[0] },
    { key: "predicted", name: tr("Usual at this distance"), num: true, cell: (l) => (l.predicted == null ? "—" : pct(l.predicted)), value: (l) => l.predicted ?? null },
    { key: "kind", name: tr("Counted by"), cell: (l) => (l.kind === "relay" ? tr("a repeater relaying") : l.kind === "observer" ? tr("an observer") : "—") },
  ];
  const emitters: Column<E>[] = [
    { key: "tx", name: tr("Repeater"), cell: (e) => nameOf(e.tx), value: (e) => nameOf(e.tx) },
    { key: "pdr", name: "PDR", num: true, cell: (e) => pct(e.pdr, 1) },
    { key: "receivers", name: tr("Receivers"), num: true, cell: (e) => `${e.redundancy_receivers} / ${e.receivers}` },
  ];
  return (
    <>
      <p className={`${cap} mb-2`}>{tr("PDR is conditional on another observer witnessing the transmission and on receiver activity. Transmissions missed by every observer are unknown. Receiver redundancy does not imply independent paths.")}</p>
      <DataTable label={tr("Delivery and redundancy")} columns={links} data={(dl.links || []).slice(0, SHOWN)} rowKey={(l) => l.tx + l.rx} />
      <p className={`${cap} mt-2`}>{tr("Up to 200 links shown, the most packets missing for their distance first. The API has every link that delivered a packet or was expected to.")}
        {!!dl.never_decoded && <>{" "}{tr`${fmt(dl.never_decoded, 0)} other pairs never decoded a packet; those the model expected to work at least ${pct(dl.silent_min_p)} of the time are in this list.`}</>}</p>
      <Fold summary={tr("Emitter delivery and receiver redundancy")}>
        <DataTable label={tr("Emitter delivery and receiver redundancy")} columns={emitters} data={(dl.emitters || []).slice(0, SHOWN)} rowKey={(e) => e.tx} />
      </Fold>
    </>
  );
}

function MarginPart({ margins }: { margins?: Margins }) {
  if (!margins) return <Missing />;
  type L = NonNullable<Margins["links"]>[number];
  const columns: Column<L>[] = [
    { key: "link", name: tr("Link"), cell: link, value: link },
    { key: "median_db", name: tr("Median margin"), num: true, cell: (l) => dB(l.median_db) },
    { key: "p10_db", name: tr("Lower decile"), num: true, cell: (l) => dB(l.p10_db) },
    { key: "n", name: tr("Receptions"), num: true },
  ];
  return (
    <>
      <p className="mb-2 text-sm">{tr("Received SNR minus the configured spreading-factor threshold; successfully received packets only.")} {dB(margins.threshold_db)}</p>
      <DataTable label={tr("Measured link margins")} columns={columns} data={(margins.links || []).slice(0, SHOWN)} rowKey={(l) => l.tx + l.rx} />
    </>
  );
}

function AirtimePart({ air }: { air?: Airtime }) {
  if (!air) return <Missing />;
  type R = NonNullable<Airtime["repeaters"]>[number];
  const columns: Column<R>[] = [
    { key: "pk", name: tr("Repeater"), cell: (n) => nameOf(n.pk), value: (n) => nameOf(n.pk) },
    { key: "subband", name: tr("Sub-band") },
    { key: "duty_1h", name: tr("Last hour"), num: true, cell: (n) => pct(n.duty_1h, 2) },
    { key: "duty_window", name: tr("Analysis window"), num: true, cell: (n) => pct(n.duty_window, 2) },
  ];
  return (
    <>
      <p className="mb-2 text-sm">{tr("Observed lower bound, including relays. Unseen transmissions are missing.")}</p>
      <div className="max-w-md text-sm">
        <TipRow k={tr("Floods")} v={air.floods || 0} />
        <TipRow k={tr("Total airtime")} v={fmt(air.total_s, 1) + " s"} />
        <TipRow k={tr("Mean airtime per flood")} v={fmt(air.mean_flood_s, 3) + " s"} />
        <TipRow k={tr("Relay overhead share")} v={air.relay_share == null ? "—" : pct(air.relay_share)} />
        <TipRow k={tr("Sub-band")} v={air.subband || "—"} />
      </div>
      <p className={`${cap} mt-2`}>{tr("Per-repeater duty and packet-type costs are available in the airtime_accounting API section. Relay overhead is separate from application traffic.")}</p>
      <Fold summary={tr("Duty cycle by repeater")}>
        <DataTable label={tr("Duty cycle by repeater")} columns={columns} data={(air.repeaters || []).slice(0, SHOWN)} rowKey={(n) => n.pk} />
      </Fold>
    </>
  );
}

const PARTS = ["", "coverage", "links", "airtime"];

function answerOf(part: string, report: Report): ReactNode {
  if (part === "links") {
    const worst = (report.delivery as Delivery | undefined)?.links?.[0];   // the most packets missing for the distance come first
    return worst?.predicted != null && worst.pdr < worst.predicted && <><b>{tr`The link that falls shortest: ${link(worst)}.`}</b>{" "}
      {tr`${pct(worst.pdr)} of packets get through, against ${pct(worst.predicted)} usual at this distance.`}</>;
  }
  const v = report.validation as ValidationData | undefined, air = report.airtime_accounting as Airtime | undefined;
  if (part === "airtime") return air?.mean_flood_s && <><b>{tr`One flooded message takes ${fmt(air.mean_flood_s, 0)} s of airtime across the mesh.`}</b>
    {air.relay_share != null && <>{" "}{tr`${pct(air.relay_share)} of it is repeaters relaying.`}</>}</>;
  if (part === "coverage") return v && (v.overall.n ? <b>{tr`${v.overall.n} pings sent after the map have tested it.`}</b> : waiting(v));
  const skill = v?.heard_24h?.ok ? v.heard_24h.forecast?.skill : null;
  if (skill == null) return null;
  return <><b>{skill > 0 ? tr`The forecast of which repeaters will be heard tomorrow makes ${pct(skill)} less error than a constant guess.`
    : tr("The forecast of which repeaters will be heard tomorrow does no better than a constant guess yet.")}</b>
    {!v!.overall.n && <>{" "}{tr("The coverage map has not been put to the test yet: it takes pings sent after it was computed.")}</>}</>;
}

export function Validation({ report = REPORT }: { report?: Report }) {
  const part = usePart(PARTS);
  const label: Record<string, string> = { "": tr("Summary"), coverage: tr("Coverage"), links: tr("Links"), airtime: tr("Airtime") };
  return (
    <ViewPage title={tr("Model validation")} answer={answerOf(part, report) || undefined}
      lede={part ? undefined : <a className="font-semibold text-ink underline decoration-ink/30 underline-offset-2 hover:decoration-ink"
        href="https://huggingface.co/spaces/evil2root/bemeshlink-validation" target="_blank" rel="noopener">{tr("Compare model versions on Hugging Face")}</a>}>
      <Parts view="validation" at={part} items={PARTS.map((id) => ({ id, label: label[id] }))} />
      {part === "" && <Summary report={report} />}
      {part === "coverage" && <>
        <Section title={tr("Public coverage validation")}><Coverage v={report.validation as ValidationData | undefined} /></Section>
        <ServedList served={(report.wardrive as { served?: Served } | undefined)?.served} />
      </>}
      {part === "links" && <>
        <Section title={tr("Delivery and redundancy")}><DeliveryPart dl={report.delivery as Delivery | undefined} /></Section>
        <Section title={tr("Measured link margins")}><MarginPart margins={report.link_margins as Margins | undefined} /></Section>
      </>}
      {part === "airtime" && <Section title={tr("Flood airtime accounting")}><AirtimePart air={report.airtime_accounting as Airtime | undefined} /></Section>}
    </ViewPage>
  );
}
