// Data quality (web/js/68-quality.js): how sure the hop attribution is (the built-in check that cuts
// known hops back to 1 byte, the learned distance prior), then in parts of their own the sources, the prefixes
// (hash collisions near the region, occupancy at its centre) and the repeaters' clocks.
import type { ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { clockDay } from "@/views/packets/data";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { nameOf, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { DataTable, type Column } from "@/design/DataTable";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { TipRow } from "@/design/Tip";
import { BarsH, LineChart } from "@/design/charts";
import { Reliability as ReliabilityChart } from "@/design/charts/Reliability";
import { CLOCK_ORDER, ClockCell, fmtOffset } from "@/design/ClockCell";
import type { Clock } from "@/lib/report";
import { PrefixOverview } from "@/views/prefixes/Prefixes";
import { Parts, usePart } from "@/design/Parts";
import { Words } from "@/views/radio/charts";

type Reliability = { confidence: number; accuracy: number; n: number };
type Check = { ok: boolean; packets: number; hops: number; ambiguous_share: number; accuracy_map: number; accuracy_legacy: number;
  mean_confidence: number; ece: number; reliability: Reliability[] };
type QualityData = { share_single_candidate: number; share_confident: number; mean_posterior: number;
  ambiguous_share_by_hash_size?: Record<string, number>; transmissions_by_hash_size?: Record<string, number>; validation?: Check };
type Prior = { mids_km: number[]; values: number[]; kbar: number; source: string };
type Resolver = { prior: Prior; legacy: Prior; p_unk: number; role_w: Record<string, number>; learned_from: { linked_pairs: number; active_located: number } };
type Source = { source: string;
  window_new_packets?: number; window_observations?: number; window_decode_errors?: number; window_hash_mismatch?: number;
  observers?: number; observers_only_here?: number; last_reception?: number | null };
type Pair = { bytes: number; prefix: string; a: string; b: string; d: number | null; risk: string; k: number };
type Collisions = { pairs: Omit<Pair, "k">[]; region_relays_sharing_1byte: number; region_relays: number; region_relays_sharing_2byte: number };
type ClockRow = Clock & { pk: string; name: string; last_advert_h: number; adverts: number; last_reboot_h: number | null };
type Clocks = { nodes: ClockRow[]; summary?: Record<string, number>; days: number };

const cap = "mb-2 text-xs text-ink-2";
const Missing = () => <p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p>;

function Check({ q }: { q?: QualityData }) {
  if (!q) return <Missing />;
  const V = q.validation;
  if (!V?.ok) return <p className={cap}>{tr("No packet in this window has every hop on a 2- or 3-byte hash with a single candidate, so the check could not run.")}</p>;
  const R = V.reliability.filter((b) => b.n >= 5);
  return (
    <>
      <Words ids={["hop", "path_hash", "ece"]} />
      <p className={cap}>{tr`${fmt(V.packets, 0)} packets whose ${fmt(V.hops, 0)} hops are known for sure (2- or 3-byte hashes, one candidate each) are cut back to 1 byte and resolved again, without their own share of the link memory. ${pct(V.ambiguous_share)} of those hops then match several repeaters.`}</p>
      <dl className="my-3 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        {([[tr("Right repeater, joint path"), pct(V.accuracy_map, 1)], [tr("Version 1 prior, no memory"), pct(V.accuracy_legacy, 1)],
          [tr("Mean confidence"), pct(V.mean_confidence, 1)], [tr("Calibration error (ECE)"), pct(V.ece, 1)]] as const).map(([k, v]) => (
          <div key={k} className="border-t border-grid pt-1.5"><dt className="text-xs text-ink-2">{k}</dt><dd className="type-title text-lg tabular-nums">{v}</dd></div>
        ))}
      </dl>
      <ReliabilityChart dots={R.map((b) => ({ predicted: b.confidence, observed: b.accuracy, n: b.n }))} cases={tr("Hops")}
        label={tr`Reliability: share of hops resolved right against the confidence given, ${R.length} confidence classes.`} />
    </>
  );
}

function PriorChart({ M }: { M?: Resolver }) {
  if (!M) return <p className="text-sm text-ink-2">{tr("No learned prior in this snapshot.")}</p>;
  const P = M.prior, L = M.legacy, mids = P.mids_km;
  const norm = (vals: number[]) => vals.map((v) => v / vals[0]);
  return (
    <>
      <p className={cap}>{P.source === "learned"
        ? tr`Learned from ${fmt(M.learned_from.linked_pairs, 0)} links between ${fmt(M.learned_from.active_located, 0)} located nodes, seen on unambiguous hops only. A node without a position counts as ${pct(P.kbar / P.values[0], 1)} of a next-door neighbour (it was ${pct(L.kbar / L.values[0], 0)} in version 1). Relays absent from the directory: ${pct(M.p_unk, 1)}. Room servers relay ${pct(M.role_w["3"] ?? 1, 0)} as often as repeaters.`
        : tr("Too few unambiguous links in this window: the version 1 prior is used.")}</p>
      <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        <li><i aria-hidden className="mr-1.5 inline-block w-3 border-t-2 border-data align-middle" />{tr("Learned, relative to 0 km")}</li>
        <li><i aria-hidden className="mr-1.5 inline-block w-3 border-t-2 border-dashed border-ink-2 align-middle" />{tr("Version 1")}</li>
      </ul>
      <LineChart x={mids.map((_, i) => i)} height={200} yMin={0} yMaxFixed={1} fmtY={(v) => pct(v)}
        fmtX={(i) => `${fmt(mids[Math.round(i)], mids[Math.round(i)] < 1 ? 2 : 0)} km`}
        series={[{ name: tr("Learned, relative to 0 km"), values: norm(P.values), color: "var(--data)" }]}
        band={norm(L.values)} bandName={tr("Version 1")}
        label={tr("Plausibility of a radio link against distance, learned and version 1, relative to two nodes side by side.")} />
    </>
  );
}

function CollisionTable({ C }: { C?: Collisions }) {
  const { openNode } = useRoute();
  if (!C) return <Missing />;
  const risk: Record<string, [number, () => string]> = { high: [2, () => tr("High")], medium: [1, () => tr("Medium")], low: [0, () => tr("Low")] };
  const columns: Column<Pair>[] = [
    { key: "bytes", name: tr("Hash"), cell: (r) => tr`${r.bytes} B` },
    { key: "prefix", name: tr("Prefix"), cell: (r) => <span className="font-key">{r.prefix.toUpperCase()}</span> },
    { key: "a", name: tr("Node A"), open: true, cell: (r) => nameOf(r.a), value: (r) => nameOf(r.a) },
    { key: "b", name: tr("Node B"), cell: (r) => nameOf(r.b), value: (r) => nameOf(r.b) },
    { key: "d", name: tr("Distance"), num: true, cell: (r) => (r.d === null ? "—" : fmt(r.d, 1) + " km") },
    { key: "risk", name: tr("Risk"), value: (r) => risk[r.risk]?.[0] ?? null, cell: (r) => <span className={r.risk === "high" ? "font-semibold" : "text-ink-2"}>{risk[r.risk]?.[1]() || r.risk}</span> },
  ];
  return (
    <>
      <DataTable label={tr("Hash collisions near the region")} columns={columns} data={C.pairs.map((p, k) => ({ ...p, k }))}
        rowKey={(r) => String(r.k)} sort="bytes" onRow={(_, r) => openNode(r.a)} />
    </>
  );
}

function ClockTable({ CK }: { CK?: Clocks }) {
  const { openNode } = useRoute();
  if (!CK) return <Missing />;
  const cs = CK.summary || {};
  const columns: Column<ClockRow>[] = [
    { key: "name", name: tr("Repeater"), value: (r) => r.name.toLowerCase() },
    { key: "category", name: tr("Clock"), cell: (r) => <ClockCell clock={r} />, value: (r) => CLOCK_ORDER.indexOf(r.category) },
    { key: "offset_s", name: tr("Offset now"), num: true, cell: (r) => fmtOffset(r.offset_s), value: (r) => (r.offset_s === null ? null : Math.abs(r.offset_s)),
      title: tr("Median of the last adverts since the clock last changed (+ = ahead)") },
    { key: "last_advert_h", name: tr("Last advert"), num: true, cell: (r) => ago(r.last_advert_h) },
    { key: "drift_s_day", name: tr("Drift"), num: true, cell: (r) => (r.drift_s_day == null ? "—" : fmtS(r.drift_s_day, 1) + tr(" s/d")),
      value: (r) => (r.drift_s_day == null ? null : Math.abs(r.drift_s_day)) },
    { key: "reboots", name: tr("Reboots 7 d"), num: true, title: tr("Clock resets seen in its adverts: only nodes without a battery-backed RTC show them"),
      cell: (r) => (r.reboots ? <>{r.reboots} <span className="text-ink-2">({tr`${ago(r.last_reboot_h)} ago`})</span></> : "0") },
    { key: "uptime_h", name: tr("Uptime"), num: true, cell: (r) => (r.uptime_h == null ? "—" : ago(r.uptime_h)),
      title: tr("Clocks that were never set count from the firmware epoch: the offset gives the uptime at the last advert") },
    { key: "adverts", name: tr("Adverts"), num: true },
  ];
  return (
    <>
      <p className={cap}>
        {tr("Offset between the time signed in each advert and when it was received, observer clocks calibrated against each other. The series is split wherever the clock jumps by more than an hour, and the current stretch is summarised by the median of its last adverts. One advert sent at boot with a reset clock therefore reads as a reboot, not as a broken clock. Thresholds match CoreScope (ON8AR): ≤5 min ok, ≤1 h drift.")}{" "}
        {tr`${cs.ok || 0} ok · ${cs.drift || 0} drifting · ${cs.wrong || 0} wrong · ${cs.reset || 0} reset at a reboot · ${cs.unset || 0} never set, over the regional repeaters that sent a signed advert in the last ${fmt(CK.days, 0)} days.`}
      </p>
      <DataTable label={tr("Repeater clocks")} columns={columns} data={CK.nodes} rowKey={(r) => r.pk} sort="category" onRow={(pk) => openNode(pk)} />
    </>
  );
}

function Sources({ rows }: { rows: Source[] }) {
  // observers but not one observation: the collection counters are missing (a restored store), not zero
  const counted = (k: "window_new_packets" | "window_observations" | "window_decode_errors" | "window_hash_mismatch") =>
    (r: Source) => (r.observers && !r.window_observations ? "—" : compact(r[k]));
  const columns: Column<Source>[] = [
    { key: "source", name: tr("Source") },
    { key: "last_reception", name: tr("Last reception"), num: true, cell: (r) => (r.last_reception ? clockDay(r.last_reception) : "—") },
    { key: "window_new_packets", name: tr("New packets"), num: true, cell: counted("window_new_packets") },
    { key: "window_observations", name: tr("Observations"), num: true, cell: counted("window_observations") },
    { key: "observers", name: tr("Observers"), num: true, cell: (r) => fmt(r.observers, 0) },
    { key: "observers_only_here", name: tr("Only here"), num: true, cell: (r) => fmt(r.observers_only_here, 0), title: tr("Observers no other source delivers: what would be lost without it") },
    { key: "window_decode_errors", name: tr("Decode errors"), num: true, cell: counted("window_decode_errors") },
    { key: "window_hash_mismatch", name: tr("Hash mismatches"), num: true, cell: counted("window_hash_mismatch"), title: tr("Packet hash recomputed locally differs from the server's") },
  ];
  return (
    <>
      <p className={cap}>{tr("Every packet is re-decoded and its hash recomputed; mismatches are rejected.")} {tr("Counts cover the analysis window.")}</p>
      <DataTable label={tr("Sources")} columns={columns} data={rows} rowKey={(r) => r.source} />
    </>
  );
}

const PARTS = ["", "sources", "prefixes", "clocks"];

export function Quality({ report = REPORT }: { report?: Report }) {
  const part = usePart(PARTS);
  const q = report.quality as QualityData | undefined;
  const meta = report.meta as { sources?: Source[]; receptions_excluded?: { off_preset?: number; tx?: number }; region: { radius_km?: number } };
  const amb = q?.ambiguous_share_by_hash_size || {}, cnt = q?.transmissions_by_hash_size || {};
  const C = report.collisions as Collisions | undefined, CK = report.clock as Clocks | undefined, sources = meta.sources || [];
  const label: Record<string, string> = { "": tr("Who relayed"), sources: tr("Sources"), prefixes: tr("Prefixes"), clocks: tr("Clocks") };
  const known = q?.validation?.ok ? q.validation : null, clocks = CK?.summary && Object.values(CK.summary).reduce((a, b) => a + b, 0);
  const answers: Record<string, () => ReactNode> = {
    "": () => q?.share_confident != null && <><b>{tr`${pct(q.share_confident)} of hops are attributed to a repeater with at least 90% certainty.`}</b>
      {known && <>{" "}{tr`Where the answer is known, the right repeater comes out ${pct(known.accuracy_map)} of the time.`}</>}</>,
    sources: () => sources.length > 0 && <b>{sources.length === 1 ? tr`Everything comes from one source: ${sources[0].source}.` : tr`${sources.length} sources feed this page.`}</b>,
    prefixes: () => !!C?.region_relays && <><b>{tr`${C.region_relays_sharing_1byte} of the ${C.region_relays} repeaters share their 1-byte hash with another node.`}</b>{" "}
      {tr`With 2 bytes, only ${C.region_relays_sharing_2byte} do. Counted within ${fmt((meta.region.radius_km || 0) + 25, 0)} km.`}</>,
    clocks: () => !!clocks && <><b>{tr`${CK!.summary!.ok || 0} of ${clocks} repeaters have a clock right to within five minutes.`}</b>{" "}
      {tr`${CK!.summary!.wrong || 0} are off by more than an hour, and ${CK!.summary!.unset || 0} were never set since they started.`}</>,
  };
  return (
    <ViewPage title={tr("Data quality")} answer={answers[part]() || undefined}>
      <Parts view="quality" at={part} items={PARTS.map((id) => ({ id, label: label[id] }))} />
      {part === "" && (
        <div className="grid gap-10 expert:gap-7 lg:grid-cols-2">
          <Section title={tr("Hop attribution, checked")}><Check q={q} /></Section>
          <div className="grid content-start gap-10 expert:gap-7">
          <Section title={tr("Link plausibility by distance")}><PriorChart M={(report.models as { resolver?: Resolver } | undefined)?.resolver} /></Section>
          <Section title={tr("Hop ambiguity by hash size")}>
            <p className={cap}>{tr("Share of transmissions whose hash matches several relay-capable nodes.")}{q?.share_single_candidate != null && " " + tr`All sizes together, ${pct(q.share_single_candidate)} of hops have a single candidate.`}</p>
            {q ? <BarsH items={Object.keys(cnt).filter((k) => k !== "4").map((k) => ({ label: tr`${k}-byte hops`, value: amb[k] || 0, tip: <TipRow k={tr("Transmissions")} v={compact(cnt[k])} /> }))}
              fmt={(v) => pct(v, 1)} unit={tr("Ambiguous (several candidates)")} /> : <Missing />}
          </Section>
          </div>
        </div>
      )}
      {part === "sources" && <>
        <Section title={tr("Sources")}><Sources rows={sources} /></Section>
        <Kpis items={[
          { label: tr("Other radio settings"), value: compact(meta.receptions_excluded?.off_preset ?? 0) },
          { label: tr("Local transmissions excluded"), value: compact(meta.receptions_excluded?.tx ?? 0) },
        ]} />
      </>}
      {part === "prefixes" && <>
        <PrefixOverview report={report} />
        <Section title={tr("Hash collisions near the region")}><CollisionTable C={C} /></Section>
      </>}
      {part === "clocks" && <Section title={tr("Repeater clocks")}><ClockTable CK={CK} /></Section>}
    </ViewPage>
  );
}
