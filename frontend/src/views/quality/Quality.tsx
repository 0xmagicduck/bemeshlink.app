// Data quality (web/js/68-quality.js): how sure the hop attribution is (the built-in check that cuts
// known hops back to 1 byte, the learned distance prior), the sources, hash collisions near the region,
// prefix occupancy at its centre and the repeaters' clocks.
import { REPORT } from "@/lib/page";
import { ago, compact, fmt, fmtS, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { nameOf, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { DataTable, type Column } from "@/design/DataTable";
import { Kpis, Section, ViewPage } from "@/design/ViewPage";
import { TipRow } from "@/design/Tip";
import { BarsH, LineChart } from "@/design/charts";
import { CLOCK_ORDER, ClockCell, fmtOffset } from "@/design/ClockCell";
import type { Clock } from "@/lib/report";
import { PrefixOverview, type Prefixes } from "./PrefixOverview";

type Reliability = { confidence: number; accuracy: number; n: number };
type Check = { ok: boolean; packets: number; hops: number; ambiguous_share: number; accuracy_map: number; accuracy_legacy: number;
  mean_confidence: number; ece: number; reliability: Reliability[] };
type QualityData = { share_single_candidate: number; share_confident: number; mean_posterior: number;
  ambiguous_share_by_hash_size?: Record<string, number>; transmissions_by_hash_size?: Record<string, number>; validation?: Check };
type Prior = { mids_km: number[]; values: number[]; kbar: number; source: string };
type Resolver = { prior: Prior; legacy: Prior; p_unk: number; role_w: Record<string, number>; learned_from: { linked_pairs: number; active_located: number } };
type Source = { source: string; packets: number; observations: number; decode_errors: number; hash_mismatch: number };
type Pair = { bytes: number; prefix: string; a: string; b: string; d: number | null; risk: string; k: number };
type Collisions = { pairs: Omit<Pair, "k">[]; region_relays_sharing_1byte: number; region_relays: number; region_relays_sharing_2byte: number };
type ClockRow = Clock & { pk: string; name: string; last_advert_h: number; adverts: number; last_reboot_h: number | null };
type Clocks = { nodes: ClockRow[]; summary?: Record<string, number>; days: number };

const cap = "mb-2 text-xs text-ink-2";
const Missing = () => <p className="text-sm text-ink-2">{tr("Not in this snapshot.")}</p>;
const dot = (color: string) => <span aria-hidden className="inline-block size-2 shrink-0 rounded-full" style={{ background: `var(${color})` }} />;

function Check({ q }: { q?: QualityData }) {
  if (!q) return <Missing />;
  const V = q.validation;
  if (!V?.ok) return <p className={cap}>{tr("No packet in this window has every hop on a 2- or 3-byte hash with a single candidate, so the check could not run.")}</p>;
  const R = V.reliability.filter((b) => b.n >= 5);
  return (
    <>
      <p className={cap}>{tr`${fmt(V.packets, 0)} packets whose ${fmt(V.hops, 0)} hops are known for sure (2- or 3-byte hashes, one candidate each) are cut back to 1 byte and resolved again, without their own share of the link memory. ${pct(V.ambiguous_share)} of those hops then match several repeaters.`}</p>
      <dl className="my-3 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        {([[tr("Right repeater, joint path"), pct(V.accuracy_map, 1)], [tr("Version 1 prior, no memory"), pct(V.accuracy_legacy, 1)],
          [tr("Mean confidence"), pct(V.mean_confidence, 1)], [tr("Calibration error (ECE)"), pct(V.ece, 1)]] as const).map(([k, v]) => (
          <div key={k} className="border-t border-grid pt-1.5"><dt className="text-xs text-ink-2">{k}</dt><dd className="type-title text-lg tabular-nums">{v}</dd></div>
        ))}
      </dl>
      <LineChart x={R.map((b) => b.confidence)} height={180} yMin={0} yMaxFixed={1} fmtY={(v) => pct(v)} fmtX={(v) => pct(v)}
        series={[{ name: tr("Share right"), values: R.map((b) => b.accuracy), color: "var(--s1)" }]}
        band={R.map((b) => b.confidence)} bandName={tr("Perfect calibration")}
        extra={(k) => <TipRow k={tr("Hops")} v={fmt(R[k].n, 0)} />}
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
      <LineChart x={mids.map((_, i) => i)} height={200} yMin={0} yMaxFixed={1} fmtY={(v) => pct(v)}
        fmtX={(i) => `${fmt(mids[Math.round(i)], mids[Math.round(i)] < 1 ? 2 : 0)} km`}
        series={[{ name: tr("Learned, relative to 0 km"), values: norm(P.values), color: "var(--s1)" }]}
        band={norm(L.values)} bandName={tr("Version 1")}
        label={tr("Plausibility of a radio link against distance, learned and version 1, relative to two nodes side by side.")} />
    </>
  );
}

function CollisionTable({ C, radius }: { C?: Collisions; radius: number }) {
  const { openNode } = useRoute();
  if (!C) return <Missing />;
  const risk: Record<string, [string, () => string]> = { high: ["--serious", () => tr("High")], medium: ["--warning", () => tr("Medium")], low: ["--idle", () => tr("Low")] };
  const columns: Column<Pair>[] = [
    { key: "bytes", name: tr("Hash"), cell: (r) => tr`${r.bytes} B` },
    { key: "prefix", name: tr("Prefix"), cell: (r) => <span className="[font-family:var(--mono)]">{r.prefix.toUpperCase()}</span> },
    { key: "a", name: tr("Node A"), open: true, cell: (r) => nameOf(r.a), value: (r) => nameOf(r.a) },
    { key: "b", name: tr("Node B"), cell: (r) => nameOf(r.b), value: (r) => nameOf(r.b) },
    { key: "d", name: tr("Distance"), num: true, cell: (r) => (r.d === null ? "—" : fmt(r.d, 1) + " km") },
    { key: "risk", name: tr("Risk"), cell: (r) => (
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs">{dot((risk[r.risk] || risk.low)[0])}{risk[r.risk]?.[1]() || r.risk}</span>
    ) },
  ];
  return (
    <>
      <p className={cap}>{tr`${C.region_relays_sharing_1byte}/${C.region_relays} regional repeaters share their 1-byte hash, ${C.region_relays_sharing_2byte} share their 2-byte hash with a relay-capable node within ${radius + 25} km.`}</p>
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

export function Quality({ report = REPORT }: { report?: Report }) {
  const q = report.quality as QualityData | undefined;
  const meta = report.meta as { sources?: Source[]; receptions_excluded?: { off_preset?: number; tx?: number }; region: { radius_km?: number } };
  const amb = q?.ambiguous_share_by_hash_size || {}, cnt = q?.transmissions_by_hash_size || {};
  const sources: Column<Source>[] = [
    { key: "source", name: tr("Source") },
    { key: "packets", name: tr("Packets"), num: true, cell: (r) => compact(r.packets) },
    { key: "observations", name: tr("Observations"), num: true, cell: (r) => compact(r.observations) },
    { key: "decode_errors", name: tr("Decode errors"), num: true },
    { key: "hash_mismatch", name: tr("Hash mismatches"), num: true, title: tr("Packet hash recomputed locally differs from the server's") },
  ];
  return (
    <ViewPage title={tr("Data quality")}>
      <Kpis items={[
        { label: tr("Single-candidate hops"), value: pct(q?.share_single_candidate) },
        { label: tr("Resolved with ≥90% posterior"), value: pct(q?.share_confident) },
        { label: tr("Mean posterior"), value: fmt(q?.mean_posterior, 3) },
        { label: tr("Other radio settings"), value: compact(meta.receptions_excluded?.off_preset ?? 0) },
        { label: tr("Local transmissions excluded"), value: compact(meta.receptions_excluded?.tx ?? 0) },
      ]} />
      <div className="grid gap-10 expert:gap-7 lg:grid-cols-2">
        <Section title={tr("Hop attribution, checked")}><Check q={q} /></Section>
        <Section title={tr("Link plausibility by distance")}><PriorChart M={(report.models as { resolver?: Resolver } | undefined)?.resolver} /></Section>
      </div>
      <div className="grid gap-10 expert:gap-7 lg:grid-cols-2">
        <Section title={tr("Hop ambiguity by hash size")}>
          <p className={cap}>{tr("Share of transmissions whose hash matches several relay-capable nodes.")}</p>
          {q ? <BarsH items={Object.keys(cnt).filter((k) => k !== "4").map((k) => ({ label: tr`${k}-byte hops`, value: (amb[k] || 0) * 100, tip: <TipRow k={tr("Transmissions")} v={compact(cnt[k])} /> }))}
            fmt={(v) => fmt(v, 1) + "%"} unit={tr("Ambiguous (several candidates)")} labelW={100} /> : <Missing />}
        </Section>
        <Section title={tr("Sources")}>
          <p className={cap}>{tr("Every packet is re-decoded and its hash recomputed; mismatches are rejected.")}</p>
          <DataTable label={tr("Sources")} columns={sources} data={meta.sources || []} rowKey={(r) => r.source} />
        </Section>
      </div>
      <Section title={tr("Hash collisions near the region")}>
        <CollisionTable C={report.collisions as Collisions | undefined} radius={meta.region.radius_km || 0} />
      </Section>
      <PrefixOverview X={report.prefixes as Prefixes | undefined} nodes={report.nodes} />
      <Section title={tr("Repeater clocks")}><ClockTable CK={report.clock as Clocks | undefined} /></Section>
    </ViewPage>
  );
}
