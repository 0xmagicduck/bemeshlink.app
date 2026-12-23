// Radio and signal, in parts: how far the repeaters carry, what each receiver hears, how the censored radio
// model holds (path loss with the links that were never decoded), its learned layer, then the earlier
// observer-corrected signal (#signal lands there).
import type { ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { locale, tr } from "@/lib/i18n";
import { compact, compass, duration, fmt, fmtS, pct, unit } from "@/lib/format";
import { nameOf, type Report } from "@/lib/report";
import { RM, COMPASS } from "@/lib/logic/models.js";
import { useRoute } from "@/app/route";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { Parts, usePart } from "@/design/Parts";
import { Note } from "@/design/States";
import { LEARN } from "@/views/wardrive/Wardrive";
import { DataTable, type Column } from "@/design/DataTable";
import { DotCI, LineChart } from "@/design/charts";
import { ChartEmpty } from "@/design/charts/frame";
import { Term } from "@/design/Term";
import { TipRow } from "@/design/Tip";
import { Calibration, Cap, Histogram, Legend, PathLoss, streetNo, Words, type LinkRow, calibrationError } from "./charts";
import { Signal, signalAnswer } from "./Signal";

type Model = { ok: boolean; reason?: string; mu: number; beta: number; xbar: number; c: number; tau: number; omega: number; path_loss_exponent: number;
  exponent_ci?: [number, number]; exponent_range?: [number, number]; converged?: boolean; n_never_decoded: number; blocked_expected: number; n_links: number; n_implausible?: number;
  implausible?: { tx_name: string; rx_name: string; snr_median: number; d_km: number }[]; attempts: number; failures: number;
  n_terrain_links?: number; n_terrain_obstructed?: number };
type Receiver = { id: string; name: string; region: boolean; model?: string; n: number; rssi_semantics: string; semantics_basis: string; slope: number | null;
  noise_dbm: number | null; noise_basis: string; desense_db: number | null; noise_swing_db: number | null; sat_share: number; rx_index: number | null; rx_se: number;
  availability: number | null; dup_share: number; counts_attempts: boolean };
type RadioData = { model: Model; naive_exponent: number; thermal_dbm: number; noise_figure_db: number; datasheet_floor: number; decode_threshold: number;
  sat_snr: number; off_band: { name: string; radio?: string }[]; noise_median_dbm: number; receivers: Receiver[]; diurnal: (number | null)[];
  snr_hist: [number, number][]; scatter: LinkRow[]; calibration: Parameters<typeof Calibration>[0]["items"]; counting_observers: number;
  terrain?: { status: string; source?: string; dataset?: string; step_km?: number } };
type Transmitter = { pk: string; name: string; tx_index: number; tx_se: number; links: number; range50_km: number | null; range90_km: number | null; handheld50_km: number | null };

function TerrainNote({ R }: { R: RadioData }) {
  const ground = R.terrain, M = R.model;
  if (ground?.status !== "available") {
    return <p className="text-xs text-ink-2">{ground?.status === "invalid-grid" ? tr("Elevation cache invalid for this region.")
      : tr("No elevation grid is available. Predictions use distance and radio measurements.")}</p>;
  }
  return (
    <p className="text-xs text-ink-2">
      {tr`Terrain available for ${compact(M.n_terrain_links)} fitted links (${compact(M.n_terrain_obstructed)} with estimated loss) · grid ${fmt(ground.step_km, 1)} km`}
      {" · "}<a href={ground.source} className="underline">{ground.dataset}</a>
    </p>
  );
}

const LEARNED_FEATURES: Record<string, () => string> = {
  logd: () => tr("Distance"), terrain_loss: () => tr("Terrain diffraction"), h_rx: () => tr("Receiver height"),
  e_tx: () => tr("Transmitter effect"), b_rx: () => tr("Receiver effect"), te_tx: () => tr("Transmitter, same direction"),
  te_rx: () => tr("Receiver, same direction"), clh_tx: () => tr("Buildings at the transmitter: height"), clc_tx: () => tr("Buildings at the transmitter: cover"),
  clh_rx: () => tr("Buildings at the receiver: height"), clc_rx: () => tr("Buildings at the receiver: cover"),
  cl_cover: () => tr("Buildings along the path: cover"), cl_height: () => tr("Buildings along the path: height"),
  near_tx: () => tr("Obstruction within 1 km of the transmitter"), near_rx: () => tr("Obstruction within 1 km of the receiver"),
};

type Learned = { ok?: boolean; applied: boolean; trained?: number; tau: number; rounds: number; sectors?: { pk: string; name?: string; sector: number; db: number }[];
  history?: { days: number; links: number; heard: number; days_per_link: number };
  cv?: { gain_per_link?: number; physical_ll?: number; learned_ll?: number; n_links?: number; rmse_heard_physical?: number | null; rmse_heard_learned?: number;
    n_heard?: number; auc_physical?: number; auc_learned?: number | null; importance?: [string, number][];
    device?: { applied: boolean; gain_per_link: number; n_links: number; block_km: number; reason?: string } } };

// report.learned (learn.py): out-of-fold scores, what the trees use, directions that lose or gain
function LearnedLayer({ report }: { report: Report }) {
  const { openNode } = useRoute();
  const L = report.learned as Learned | undefined;
  if (!L?.ok) return <ChartEmpty text={tr("The learned layer is not available in this snapshot.")} />;
  const cv = L.cv || {}, hand = (report.wardrive as { learned?: { applied?: boolean; reason?: string } } | undefined)?.learned || {};
  const when = L.trained ? new Date(L.trained * 1000).toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
  const items = [
    { label: tr("Gain per link, left out"), value: fmtS(cv.gain_per_link, 3, 3), note: <><Term id="log_loss">nat</Term> · {tr`log likelihood ${compact(cv.physical_ll)} → ${compact(cv.learned_ll)} over ${compact(cv.n_links)} links`}</> },
    { label: tr("Heard links, SNR error"), value: cv.rmse_heard_physical == null ? "—" : `${fmt(cv.rmse_heard_learned, 1)} dB`,
      note: tr`${fmt(cv.rmse_heard_physical, 1)} dB for the physical model · ${compact(cv.n_heard)} links heard` },
    ...(cv.auc_learned == null ? [] : [{ label: tr("Heard pairs ranked above silent ones"), value: pct(cv.auc_learned, 1, 1),
      note: tr`${pct(cv.auc_physical, 1, 1)} for the physical model · AUC over pairs left out` }]),
    ...(L.history ? [{ label: tr("Link history"), value: duration(L.history.days * 86400),
      note: tr`${compact(L.history.links)} pairs, ${compact(L.history.heard)} heard, seen ${duration(L.history.days_per_link * 86400)} each on average` }] : []),
  ];
  // states, not figures: which links the layer serves, and why
  const uses: { k: string; on: boolean; why: string }[] = [
    { k: tr("Links between repeaters"), on: L.applied, why: L.applied ? tr`beats the physical model on links left out` : tr`does not beat the physical model on links left out` },
    { k: tr("Handhelds"), on: !!hand.applied, why: (hand.reason && LEARN()[hand.reason] || "—").replace(/^[^:]*:\s*/, "") },
    ...(cv.device ? [{ k: tr("Street links (discoveries)"), on: cv.device.applied, why: (cv.device.applied ? `${fmtS(cv.device.gain_per_link, 3)} nat` : streetNo(cv.device.reason).replace(/^[^:]*:\s*/, "")) + " · "
      + tr`${compact(cv.device.n_links)} links from MeshMapper discoveries, held out by squares of ${fmt(cv.device.block_km, 1)} km` }] : []),
  ];
  return (
    <>
      <Kpis items={items} />
      <div className="mt-5 max-w-4xl"><DataTable label={tr("Where the layer is used")} data={uses} rowKey={(r) => r.k} columns={[
        { key: "k", name: tr("Where the layer is used") }, { key: "on", name: tr("Applied"), cell: (r) => (r.on ? tr("yes") : tr("no")) }, { key: "why", name: tr("Why") }]} /></div>
      <p className="mt-2 text-xs text-ink-2">{tr`${L.rounds} trees, retrained ${when} · shadowing left ${fmt(L.tau, 1)} dB`}</p>
      <div className="mt-5 grid gap-x-10 gap-y-6 lg:grid-cols-2">
        <div>
          <h3 className="mb-1 text-sm font-semibold">{tr("What the trees use")}</h3>
          <table className="w-full border-collapse text-sm" aria-label={tr("What the trees use")}>
            <tbody>{(cv.importance || []).slice(0, 8).map(([k, v]) => (
              <tr key={k}><td className="border-b border-grid px-2 py-1">{LEARNED_FEATURES[k]?.() || k}</td>
                <td className="border-b border-grid px-2 py-1 text-right tabular-nums">{pct(v)}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <div>
          <h3 className="mb-1 text-sm font-semibold">{tr("Directions that differ most")}</h3>
          <DataTable label={tr("Directions that differ most")} data={L.sectors || []} rowKey={(r) => r.pk + r.sector} sort="db"
            onRow={(_, r) => openNode(r.pk)} columns={[
              { key: "name", name: tr("Repeater"), cell: (r) => r.name || nameOf(r.pk), value: (r) => (r.name || "").toLowerCase() },
              { key: "sector", name: tr("Toward"), cell: (r) => compass(COMPASS[r.sector]) },
              { key: "db", name: tr("vs model"), num: true, cell: (r) => `${fmtS(r.db, 1, 1)} dB`, title: tr("Mean residual of the repeater's links in that direction, shrunk towards zero") },
            ]} />
        </div>
      </div>
    </>
  );
}

const median = (values: number[]) => values.slice().sort((a, b) => a - b)[values.length >> 1];
/** null: not even the shortest link reaches that probability. */
const farther = (km: number | null, p = 0.5) => (km === null ? tr`never ${pct(p)}` : unit(km < 0.05 ? "<" + fmt(0.1) : fmt(km, 1, 1), "km"));
// a range that does not exist ranks under every other
const reach = (T: Transmitter[], key: "range50_km" | "handheld50_km") => median(T.map((t) => t[key] ?? -1));

const transmittersOf = (report: Report) => report.nodes.filter((n) => n.region && (n.tx_links as number) > 0 && n.tx_index !== null)
  .map((n) => ({ ...n, links: n.tx_links })) as unknown as Transmitter[];

/** How far the repeaters carry: the chance of a link by distance, then each repeater. */
function Range({ report, R }: { report: Report; R: RadioData }) {
  const { openNode } = useRoute();
  const M = R.model, transmitters = transmittersOf(report);
  const comp = (report.planner as { assumptions?: { companion_offset_db: number } } | undefined)?.assumptions?.companion_offset_db ?? -10;
  const best = Math.max(0, ...transmitters.map((t) => t.tx_index));
  const lds = Array.from({ length: 61 }, (_, k) => -0.6 + (k * 2.4) / 60);
  // between repeaters the model has its own blockage level, not the street's (radio.py: block_relay)
  const chance = (e: number, relay = true) => lds.map((x) => RM.link(M, Math.pow(10, x), e, 0, 0, false, relay));
  const plSeries = [
    { name: tr("Best regional repeater ↔ average node"), values: chance(best), color: "var(--s3)" },
    { name: tr("Average node ↔ average node"), values: chance(0), color: "var(--data)" },
    { name: tr`Handheld (${fmtS(comp, 0)} dB) ↔ average node`, values: chance(comp, false), color: "var(--s2)" },
    { name: tr("Nothing in the way of that handheld"), values: lds.map((x) => RM.open(M, Math.pow(10, x))), color: "var(--rule-2)" },
  ];
  const ranges: Column<Transmitter>[] = [
    { key: "name", name: tr("Repeater"), cell: (r) => <b>{r.name}</b>, value: (r) => r.name.toLowerCase() },
    { key: "tx_index", name: tr("Transmit effect"), num: true, cell: (r) => `${fmtS(r.tx_index, 1, 1)} ±${fmt(1.96 * r.tx_se, 1, 1)} dB` },
    { key: "links", name: tr("Links"), num: true },
    { key: "range50_km", name: tr("Range, 50%"), num: true, cell: (r) => farther(r.range50_km), value: (r) => r.range50_km ?? -1, title: tr("Distance at which a link to an average node works with probability 50%") },
    { key: "range90_km", name: tr("Range, 90%"), num: true, cell: (r) => farther(r.range90_km, 0.9), value: (r) => r.range90_km ?? -1, title: tr("Distance at which a link to an average node works with probability 90%") },
    { key: "handheld50_km", name: tr("Handheld, 50%"), num: true, cell: (r) => farther(r.handheld50_km), value: (r) => r.handheld50_km ?? -1, title: tr`Same for a handheld at street level (${fmtS(comp, 0)} dB)` },
  ];
  return (
    <>
      <Section title={tr("Chance that a link works, by distance")}>
        <Cap>{tr("For a pair never measured: the chance that nothing blocks the path, times the chance that its signal clears the decode threshold over the unknown shadowing. The grey line is the blockage part alone, for a handheld: down in the street a building is often in the way, while repeaters on roofs hardly ever meet one.")}</Cap>
        <Legend items={plSeries.map((se) => [se.name, se.color])} />
        <LineChart x={lds} height={260} yMin={0} yMaxFixed={1} fmtY={(v) => pct(v)} series={plSeries}
          xTicks={[0.5, 1, 2, 5, 10, 20, 50].map(Math.log10)} fmtX={(x) => fmt(Math.pow(10, x), Math.pow(10, x) < 3 ? 1 : 0) + " km"} />
      </Section>
      <Section title={tr("Range of regional repeaters")}>
        <Cap>{tr("From the transmit effect of each repeater in the censored model, toward an average node and toward a handheld at street level. Click a row for the detail.")}</Cap>
        <DataTable label={tr("Range of regional repeaters")} columns={ranges} data={transmitters} rowKey={(r) => r.pk} sort="range50_km" onRow={(pk) => openNode(pk)} />
      </Section>
    </>
  );
}

/** "869.618,62.5,8,5" as the firmware reports it: frequency, bandwidth, SF, CR. */
const profile = (radio?: string) => {
  const [mhz, khz, sf, cr] = (radio || "").split(",").map(Number);
  return cr ? `${fmt(mhz, 3)} MHz, ${fmt(khz, 2)} kHz, SF${sf}, CR${cr}` : radio || "?";
};

function ReceiversPart({ report, R }: { report: Report; R: RadioData }) {
  const radio = report.meta.radio as { sf: number; bw_khz: number };
  const noise = noisy(R).slice(0, 20)
    .map((r) => ({ label: (r.region ? "● " : "") + r.name, v: r.desense_db!, tip: <>
      <TipRow k={tr("Noise floor")} v={fmt(r.noise_dbm) + " dBm"} /><TipRow k={tr("Daily swing")} v={fmt(r.noise_swing_db, 1) + " dB"} /><TipRow k={tr("Receptions")} v={compact(r.n)} />
    </> }));
  // the report counts in UTC, the page in the reader's hours
  const off = Math.round(new Date(report.meta.generated * 1000).getTimezoneOffset() / 60);
  const dn = R.diurnal.map((_, h, day) => day[(h + off + 24) % 24]), dv = dn.filter((v): v is number => v !== null);
  // the text is built only when there is a value: a receiver with no floor has no basis either
  const dash = (v: number | null, s: () => string) => (v === null ? "—" : s());
  const receivers: Column<Receiver>[] = [
    { key: "name", name: tr("Observer"), value: (r) => r.name.toLowerCase(), cell: (r) => <>
      <b>{r.name}</b>{r.region && <span className="ml-1.5 rounded border border-[var(--rule-2)] px-1 text-xs whitespace-nowrap">{tr("in region")}</span>}
      <div className="text-xs text-ink-2">{r.model || ""}</div></> },
    { key: "n", name: tr("Receptions"), num: true, cell: (r) => compact(r.n) },
    { key: "rssi_semantics", name: tr("RSSI reads"), title: tr("signal: power of the packet itself (rises 1 dB per dB of SNR at low SNR); total: everything in the channel"),
      cell: (r) => <>{r.rssi_semantics}<div className="text-xs whitespace-nowrap text-ink-2">{tr(r.semantics_basis)}{r.slope !== null ? tr`, slope ${fmt(r.slope, 2)}` : ""}</div></> },
    { key: "noise_dbm", name: tr("Noise floor"), num: true, cell: (r) => dash(r.noise_dbm, () => `${fmt(r.noise_dbm, 1, 1)} dBm${r.noise_basis !== "rssi" ? ` (${tr(r.noise_basis)})` : ""}`) },
    { key: "desense_db", name: tr("Desense"), num: true, cell: (r) => dash(r.desense_db, () => fmtS(r.desense_db, 1, 1) + " dB"),
      title: tr("Noise floor above kTB + noise figure: local interference, a noisy power supply, a poor filter") },
    { key: "noise_swing_db", name: tr("Daily swing"), num: true, cell: (r) => dash(r.noise_swing_db, () => fmt(r.noise_swing_db, 1, 1) + " dB") },
    { key: "sat_share", name: tr("SNR pinned"), num: true, cell: (r) => pct(r.sat_share),
      title: tr`Share of receptions above ${R.sat_snr} dB SNR, where the RSSI replaces the saturated SNR estimate` },
    { key: "rx_index", name: tr("Receive effect"), num: true, cell: (r) => dash(r.rx_index, () => `${fmtS(r.rx_index, 1, 1)} ±${fmt(1.96 * r.rx_se, 1, 1)} dB`),
      title: tr("dB of SNR it adds to every link vs an average receiver, from the censored model") },
    { key: "availability", name: tr("Availability"), num: true, cell: (r) => dash(r.availability, () => pct(r.availability)),
      title: tr("Share of copies it should decode that it logs: collisions, its own transmissions, upload gaps") },
    { key: "dup_share", name: tr("Logs every copy"), value: (r) => r.dup_share, title: tr("Observers that keep every copy of a flood let the model count failed attempts"),
      cell: (r) => <>{r.counts_attempts ? tr("yes") : tr("no")}<div className="text-xs text-ink-2">{pct(r.dup_share)}</div></> },
  ];
  return (
    <>
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-2">
        <Section title={tr("Receiver noise above the thermal floor")}>
          <Cap>{tr("Estimated receiver noise above the thermal floor and assumed noise figure. ● marks observers in the region.")} {tr("The 20 noisiest; the table has them all.")}</Cap>
          {noise.length ? <DotCI items={noise} name={tr("Above thermal + NF")} unit=" dB" /> : <ChartEmpty text={tr("No receiver reports a usable RSSI.")} />}
        </Section>
        <Section title={tr("Daily noise profile")}>
          <Cap>{tr("Median over observers of the hourly noise floor minus their own median floor.")}</Cap>
          {dv.length >= 6 ? <LineChart x={dn.map((_, h) => h)} series={[{ name: tr("Noise vs own floor"), values: dn, color: "var(--data)" }]}
            fmtX={(h) => String(h).padStart(2, "0") + ":00"} fmtY={(v) => fmtS(v, 1) + " dB"} yMin={Math.min(-1, ...dv) - 0.2} yMaxFixed={Math.max(1, ...dv) + 0.2} height={170} />
            : <ChartEmpty text={tr("Not enough receivers with an hourly noise floor.")} />}
          {!!R.off_band.length && <p className="mt-2 text-xs text-ink-2">
            {tr`Other radio profiles are reported by ${R.off_band.map((o) => `${o.name} (${profile(o.radio)})`).join(", ")}. The analysis retains compatible receptions (SF${radio.sf}, ${fmt(radio.bw_khz, 1)} kHz).`}</p>}
        </Section>
      </div>
      <Section title={tr("Receivers")}>
        <Words ids={["snr", "observer"]} />
        <Cap>{tr("Calibration of every observer from its SNR and RSSI, and its part in the censored model.")}</Cap>
        <DataTable label={tr("Receivers")} columns={receivers} data={R.receivers} rowKey={(r) => r.id} sort="n" />
      </Section>
    </>
  );
}

function ModelPart({ report, R }: { report: Report; R: RadioData }) {
  const { params, setParams } = useRoute();
  const M = R.model, radio = report.meta.radio as { sf: number };
  const [day, ci] = [M.exponent_range, M.exponent_ci || [null, null]], left = (M.implausible || []).slice(0, 3);
  const showSilent = params.silent !== "0";
  return (
    <>
      {M.converged === false && <Note tone="warning">{tr("The model stopped before it settled in this run: read its figures as provisional.")}</Note>}
      <TerrainNote R={R} />
      <Kpis items={[
        // the interval of one fit is far narrower than what the figure does from one day to the next
        { label: tr("Path-loss exponent"), value: fmt(M.path_loss_exponent, 2), note: day ? tr`${fmt(day[0], 2)}–${fmt(day[1], 2)} from one day to the next · naive fit ${fmt(R.naive_exponent, 2)}`
          : tr`90% interval ${fmt(ci[0], 2)}–${fmt(ci[1], 2)} · naive fit ${fmt(R.naive_exponent, 2)}` },
        { label: tr("Effective decode threshold"), value: fmt(R.decode_threshold) + " dB", note: tr`datasheet ${fmt(R.datasheet_floor)} dB at SF${radio.sf}` },
        { label: tr("Shadowing / fading"), value: `${fmt(M.tau, 1)} / ${fmt(M.omega, 1)} dB`, note: tr("from link to link / from packet to packet") },
        { label: tr("Pairs never decoded"), value: compact(M.n_never_decoded), note: tr`${pct(M.blocked_expected / Math.max(1, M.n_never_decoded))} put down to blockage · ${compact(M.n_links)} links in all` },
        { label: tr("Counted attempts"), value: compact(M.attempts), note: tr`${R.counting_observers} observers log every copy · ${pct(1 - M.failures / Math.max(1, M.attempts), 1)} decoded, most pairs being out of reach` },
        { label: tr("Median receiver noise"), value: fmt(R.noise_median_dbm, 0) + " dBm", note: tr`kTB + ${fmt(R.noise_figure_db, 0)} dB noise figure = ${fmt(R.thermal_dbm, 0)} dBm` },
      ]} />
      {!!M.n_implausible && <p className="text-xs text-ink-2">{tr`${M.n_implausible} left out, stronger than free space allows: ${left.map((x) => `${x.tx_name} → ${x.rx_name} (${tr`${fmt(x.snr_median, 0)} dB at ${fmt(x.d_km, 0)} km`})`).join(", ")}`}</p>}
      <div className="grid gap-x-10 gap-y-8 lg:grid-cols-2">
        <Section title={tr("Path loss once the missing links are modelled")}>
          <Cap>{tr("One dot per directed link touching the region: its mean SNR, estimated from what was decoded")} <em>{tr("and")}</em> {tr("what was not (failed attempts, saturated readings, pairs that never decoded). Solid line: fitted distance law. Dashed: the naive fit on decoded links only, flattened because weak links are never seen.")}</Cap>
          <Legend items={[[tr("Observer-measured"), "var(--s3)"], [tr("Repeater-measured"), "var(--s2)"], [tr("Never decoded"), "var(--ink-2)"]]}>
            <li className="ml-auto"><label className="inline-flex items-center gap-1.5 max-sm:min-h-11">
              <input type="checkbox" checked={showSilent} onChange={(e) => setParams({ silent: e.target.checked ? "" : "0" })} />{tr("show never-decoded pairs")}
            </label></li>
          </Legend>
          <PathLoss rows={R.scatter} model={M} naive={(report.signal as { model?: Parameters<typeof PathLoss>[0]["naive"] } | undefined)?.model} showSilent={showSilent} />
        </Section>
        <div className="grid content-start gap-8">
        <Section title={tr("SNR as the radios report it")}>
          <Cap>{tr("Every reception in the window. Nothing is logged below the decode threshold (truncation), and the estimate stops climbing in the low teens (saturation): above the third line the model reads the signal from the RSSI and the receiver's noise floor instead.")}</Cap>
          <Histogram bins={R.snr_hist.filter(([x]) => x >= -25 && x <= 25)} marks={[
            { x: R.decode_threshold, label: tr`effective threshold ${fmt(R.decode_threshold)} dB`, color: "var(--ink)", right: true },
            { x: R.datasheet_floor, label: tr`datasheet ${fmt(R.datasheet_floor, 0)} dB`, color: "var(--ink-2)", dash: "4 3", right: true },
            { x: R.sat_snr, label: tr`RSSI takes over above ${fmt(R.sat_snr, 0)} dB`, color: "var(--s2)", dash: "4 3" },
          ]} />
        </Section>
        <Section title={tr("Does the model predict what gets decoded?")}>
          <Cap>{tr("Compare fitted and calibrated packet probabilities with observed reception. The calibration for each transmitter is learned from other transmitter groups in this window.")}</Cap>
          {R.calibration.length ? <Calibration items={R.calibration} /> : <ChartEmpty text={tr("No receiver logs every copy it hears: nothing to check against.")} />}
        </Section>
        </div>
      </div>
    </>
  );
}

const noisy = (R: RadioData) => R.receivers.filter((r) => r.noise_basis === "rssi" && r.desense_db !== null).sort((a, b) => b.desense_db! - a.desense_db!);

/** Each part answers its own question before it draws anything. */
function answerOf(part: string, report: Report, R: RadioData): ReactNode {
  if (part === "receivers") {
    const loud = noisy(R)[0];
    return <><b>{tr`Half of the receivers hear a noise floor of ${unit(fmt(R.noise_median_dbm, 0), "dBm")} or more, ${unit(fmt(R.noise_median_dbm - R.thermal_dbm, 0), "dB")} above what physics allows.`}</b>
      {loud && <>{" "}{tr`The noisiest: ${loud.name}, ${unit(fmtS(loud.desense_db, 0), "dB")}.`}</>}</>;
  }
  if (part === "model") {
    const off = calibrationError(R.calibration);
    return <><b>{tr`The signal drops by ${unit(fmt(10 * R.model.path_loss_exponent, 0), "dB")} each time the distance is ten times longer.`}</b>
      {off && <>{" "}{tr`Between nodes in reach, the predicted share of packets is ${fmt(off.points, 0)} points from the observed one on average.`}</>}</>;
  }
  if (part === "signal") return signalAnswer(report);
  if (part === "learned") {
    const L = report.learned as Learned | undefined, cv = L?.cv, hand = (report.wardrive as { learned?: { applied?: boolean } } | undefined)?.learned;
    return !!L?.ok && <><b>{L.applied ? tr("Between repeaters, the learned layer now corrects the physical model.") : tr("The learned layer does not beat the physical model yet: it is not used.")}</b>
      {cv?.auc_learned != null && <>{" "}{tr`Given one pair that hears each other and one that does not, it tells which is which ${pct(cv.auc_learned, 1, 1)} of the time, against ${pct(cv.auc_physical, 1, 1)}.`}</>}
      {L.applied && !hand?.applied && <>{" "}{tr("Not used for handhelds in the street.")}</>}</>;
  }
  const T = transmittersOf(report);
  if (part || !T.length) return null;
  // only the repeaters with a measured link have a range: not a random sample of them all
  const far = reach(T, "range50_km"), hand = reach(T, "handheld50_km");
  return <>{far >= 0 && <><b>{tr`Half of the ${T.length} repeaters with a measured link have an even chance of another at ${farther(far)} or more.`}</b>{" "}</>}
    {hand < 0 ? tr("With a handheld in the street, half of them never have an even chance.") : tr`With a handheld in the street, that distance falls to ${farther(hand)}.`}</>;
}

const PARTS = ["", "receivers", "model", "learned", "signal"];

export function Radio({ report = REPORT }: { report?: Report }) {
  const { anchor } = useRoute();
  const R = report.radio as RadioData | undefined, ok = R?.model?.ok;
  const asked = usePart(PARTS), part = anchor === "signal" ? "signal" : asked;   // #signal is an old link that still circulates
  const label: Record<string, string> = { "": tr("Range"), receivers: tr("Receivers"), model: tr("Model"), learned: tr("Learned layer"), signal: tr("Corrected signal") };
  return (
    <ViewPage title={tr("Radio & signal")} answer={(ok || part === "signal") && answerOf(part, report, R!)}>
      <Parts view="radio" at={part} items={PARTS.map((id) => ({ id, label: label[id] }))} />
      {part === "signal" ? <Signal report={report} />
        : !ok ? <p className="text-sm text-ink-2">{tr`Radio model unavailable · ${tr(R?.model?.reason || "radio model unavailable")}`}</p>
          : part === "receivers" ? <ReceiversPart report={report} R={R} />
            : part === "model" ? <ModelPart report={report} R={R} />
              : part === "learned" ? (
                <Section title={tr("Learned layer")}>
                  <Cap>{tr("Boosted decision trees fitted on every link the store has seen, failures and never-decoded pairs included, to predict what the physical model leaves to chance: antenna patterns, buildings along the path, receivers below the roofs. Scored on links it never saw (five groups of pairs) against the physical model alone; handhelds only get it once wardriving shows it predicts their pings better.")}</Cap>
                  <LearnedLayer report={report} />
                </Section>
              ) : <Range report={report} R={R} />}
    </ViewPage>
  );
}
