// A repeater's sheet (old web/js/70-node.js), opened by #node=<pk> over whatever view is open: from a
// table row (its name moves into the sheet's title), from a map marker (the sheet grows
// from the marker's projected point), from the search or a finding. Back, Escape or Close shut it.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { slideFrom } from "@/design/motion";
import { Bell, BellRing, Share2 } from "lucide-react";
import { HAS_ASK, MERLE, REPORT, useSections } from "@/lib/page";
import { SectionsNote } from "@/design/SectionsNote";
import { LoadFailed } from "@/design/LoadFailed";
import { FAILED, type Failed } from "@/lib/lazy";
import { ago, compact, duration, fmt, fmtS, pct } from "@/lib/format";
import { language, locale, tr } from "@/lib/i18n";
import { clockOf, nameOf, neighboursOf, nodeOf, observerOf, type ActionCode, type Incident, type Neighbour, type Report } from "@/lib/report";
import { areaName, availOf, fell, isOut, relayStory, relayTags, stateOf, type Repeater } from "@/lib/relays";
import { checkText, causeText } from "@/lib/outages";
import { ownerChecklist } from "@/lib/logic/owner.js";
import { clockTime, loadPackets, packetHas, packetType, type Packets } from "@/lib/packets";
import { surfaceOf, useRoute } from "@/app/route";
import { usePwa } from "@/app/pwa";
import { Button } from "@/design/ui/button";
import { Sheet } from "@/design/ui/sheet";
import { StatusMark } from "@/design/StatusMark";
import { ClockCell, clockTitle } from "@/design/ClockCell";
import { DataTable, type Column } from "@/design/DataTable";
import { LineChart } from "@/design/charts";
import { Note } from "@/design/States";
import { useAtlas } from "@/views/map/Atlas";
import { askAbout } from "@/views/merle/Bubble";
import { BemeshCheck, bemeshOf } from "./bemesh";
import { History, useHistory } from "./History";

export { resetHistory } from "./History";

const H3 = "type-title mb-3 text-base";
const num = (n: Repeater, k: string) => n[k] as number | null | undefined;

function Neighbours({ pk, report }: { pk: string; report: Report }) {
  const { openNode, mode } = useRoute();
  const muted = (v: number | null) => (v === null ? "—" : <span className="text-ink-2">~{fmt(v, 0)}</span>);
  const cols: Column<Neighbour>[] = [
    { key: "pk", name: tr("Neighbour"), cell: (r) => nameOf(r.pk), value: (r) => nameOf(r.pk) },
    { key: "w", name: tr("Packets"), num: true, cell: (r) => compact(r.w) },
    { key: "d", name: "km", num: true, cell: (r) => fmt(r.d, 1) },
    ...(mode === "expert" ? [{ key: "snr_out", name: "SNR →", num: true, cell: (r) => (r.snr_out === null ? muted(r.pred_out) : fmt(r.snr_out, 1)), title: tr("measured median (model estimate in grey)") } as Column<Neighbour>,
    { key: "snr_in", name: "SNR ←", num: true, cell: (r) => (r.snr_in === null ? muted(r.pred_in) : fmt(r.snr_in, 1)) } as Column<Neighbour>] : []),
  ];
  const rows = neighboursOf(pk).slice().sort((x, y) => y.w - x.w).slice(0, 25);
  if (!rows.length) return <p className="text-ink-2">{tr`No link with another repeater seen in the last ${report.meta.window_h} hours.`}</p>;
  return <DataTable label={tr("Neighbours (from packet paths)")} columns={cols} data={rows} rowKey={(r) => r.pk} sort="w"
    onRow={(k) => nodeOf(k) && openNode(k)} />;
}

/** The latest packets it sent or relayed, from packets.json (Expert). */
function NodePackets({ pk }: { pk: string }) {
  const [P, setP] = useState<Packets | null | undefined | Failed>(undefined);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  useEffect(() => {
    let live = true;
    loadPackets().then((x) => live && setP(x));
    return () => { live = false; };
  }, [attempt]);
  if (P === FAILED) return <section><h3 className={H3}>{tr("Latest packets")}</h3><LoadFailed retry={retry} /></section>;
  // no packet list beside this report: the section has nothing to show
  if (P === null || (P && !P.packets)) return null;
  const mine = P ? P.packets.filter((p) => packetHas(P, p, pk)).slice(0, 8) : [];
  return (
    <section>
      <h3 className={H3}>{tr("Latest packets")}</h3>
      {P === undefined ? <p className="text-sm text-ink-2">{tr("Loading the packet list…")}</p>
        : !mine.length ? <p className="text-sm text-ink-2">{tr("None among the latest packets kept.")}</p> : (
          <ul className="grid gap-1 text-sm">
            {mine.map((p) => {
              const own = p.o !== null && P.nodes[p.o][0] === pk;
              const hop = p.tx.find((t) => t[2] !== null && P.nodes[t[2]][0] === pk);
              return (
                <li key={p.h}>
                  <a href={`#packets?h=${encodeURIComponent(p.h)}`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">
                    {clockTime(p.t)} {packetType(p.type)}
                  </a>{" "}
                  <span className="text-ink-2">{own ? tr("sent") : tr`relayed (${pct(hop![3] / 100)})`}</span>
                </li>
              );
            })}
          </ul>
        )}
    </section>
  );
}

const PAGE = { fr: "/relais/", nl: "/repeater/", en: "/relay/" }, MINE = { fr: "/noeud", nl: "/mijn-node", en: "/node" };
const CLAIM = { fr: "/mon-repeteur", nl: "/mijn-repeater", en: "/my-repeater" };
const canShare = () => typeof navigator.share === "function";

/** The page to pass on (pages.py): it opens without the dashboard and previews in a chat. */
function Share({ n }: { n: Repeater }) {
  const [text, setText] = useState<string | null>(null);
  const url = new URL(PAGE[language()] + n.pk, /^http/.test(location.protocol) ? location.href : "https://bemeshlink.app").href;
  const share = async () => {
    try {
      if (canShare()) await navigator.share({ title: n.name, url });
      else { await navigator.clipboard.writeText(url); setText(tr("Link copied")); }
    } catch (e) { if ((e as Error)?.name !== "AbortError") setText(url); }
  };
  return <Button size="touch" className="min-w-0" onClick={share}><Share2 size={16} aria-hidden /><span role="status" className="truncate select-text">{text || tr("Share it")}</span></Button>;
}

/** Outage alerts for this repeater (the PWA watch); offered only where alerts can work. */
function Watch({ pk, out }: { pk: string; out: boolean }) {
  const [pwa, app] = usePwa();
  if (!pwa.supported) return null;
  const on = pwa.watch.includes(pk);
  return (
    <Button size="touch" variant={on ? "plain" : "solid"} aria-pressed={on} onClick={() => app.toggleWatch(pk)} className="aria-pressed:bg-surface-2">
      {on ? <BellRing size={16} aria-hidden /> : <Bell size={16} aria-hidden />}{on ? out ? tr("You will be told when it is back") : tr("Outage alerts on") : out ? tr("Alert me when it is back") : tr("Alert me if it goes down")}
    </Button>
  );
}

const day = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

const names = (keys: string[]) => new Intl.ListFormat(locale()).format(keys.map(nameOf));

/** What its owner can do, from what the network saw of it (lib/logic/owner.js). */
function Owner({ items, open }: { items: ReturnType<typeof ownerChecklist>; open?: ActionCode }) {
  const text = ({ code, n = 0 }: (typeof items)[number]): [string, string] => ({
    reboots: [tr("Check its power supply"), tr`Its clock shows ${n} restarts this week.`],
    night: [tr("Check the battery, and the solar panel if it has one."), tr("It often goes silent at night and works by day.")],
    flapping: [tr("Look for a loose supply or antenna cable"), tr`It fell silent ${n} times in 30 days.`],
    busy: [tr("Limit what it relays: set flood.max.unscoped 4, and a region scope."), tr`It transmits ${pct(n, 1)} of the time; the law allows 10%.`],
    weak: [tr("Check the antenna, its cable and its height"), tr`Its links carry ${fmt(-n, 0)} dB less than the terrain and its settings predict.`],
    clock: [tr("Set its clock"), tr("The app does it when you log in to the repeater.")],
    settings: [tr("Correct its settings"), tr`Settings to fix: ${n}. Each command is further down.`],
  } as Record<string, [string, string]>)[code] ?? [checkText(code as ActionCode), ""];
  return (
    <ol className="grid gap-3">
      {items.map((x, i) => {
        const [todo, why] = text(x);
        return (
          <li key={x.code} className="grid grid-cols-[1.5rem_minmax(0,1fr)]">
            <b aria-hidden className="type-title tabular-nums">{!open && items.length > 1 ? i + 1 : "→"}</b>
            <span><b className="block">{todo}</b>{why && <span className="text-ink-2">{why}</span>}</span>
          </li>
        );
      })}
    </ol>
  );
}

const Line = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="grid gap-x-4 gap-y-0.5 border-b border-grid py-2.5 sm:grid-cols-[9rem_minmax(0,1fr)]"><dt className="font-semibold">{label}</dt><dd>{children}</dd></div>
);

/** What its owner says of it (repeaters.py), asked again at each opening: a description reported meanwhile is hidden. */
function Described({ pk }: { pk: string }) {
  const [rows, setRows] = useState<[string, string][]>();
  useEffect(() => {
    let live = true;
    fetch(`/api/v1/repeaters/${pk}?lang=${language()}`, { cache: "no-store" }).then((r) => r.json()).then((x) => live && setRows(x.rows)).catch(() => {});
    return () => { live = false; };
  }, [pk]);
  return !!rows?.length && (
    <section>
      <h3 className={H3}>{tr("Described by its owner")}</h3>
      <dl className="border-t border-grid whitespace-pre-line [overflow-wrap:anywhere]">{rows.map(([label, value]) => <Line key={label} label={label}>{value}</Line>)}</dl>
      <a className={LINK} href={`${PAGE[language()]}${pk}#rl-described`}>{tr("Report this description")}</a>
    </section>
  );
}

/** The open outage: since when, why as far as anyone saw, what the mesh loses, what to do. */
function Outage({ n, incident, now, ready, todo }: { n: Repeater; incident?: Incident; now: number; /** The outages are in the page. */ ready: boolean; todo: ReturnType<typeof ownerChecklist> }) {
  const at = incident?.last ?? fell(n, now), cut = incident?.impact.cut ?? [], lost = incident?.impact.n_cut ?? cut.length;
  const before = incident?.impact.relays_24h_before;
  return (
    <section aria-label={tr("This outage")}>
      <dl className="mt-4 border-t border-ink text-sm">
        <Line label={tr("Last sign of life")}>{day(at)} <span className="text-ink-2">({tr`${duration(now - at)} ago`})</span></Line>
        {!incident && !ready ? <div className="border-b border-grid py-2.5"><SectionsNote /></div> : <>
        <Line label={tr("Cause")}>{causeText(incident?.cause ?? { code: "unknown" })}</Line>
        <Line label={tr("Effect")}>{lost ? <>{lost === 1 ? tr("One repeater lost its only known path:") : tr`${lost} repeaters lost their only known path:`}{" "}{cut.length > 0 && <span className="mt-1 block text-ink-2">{names(cut.slice(0, 5))}{lost > 5 && "…"}</span>}</>
          : before ? tr`It relayed ${compact(before)} messages in the 24 hours before.` : tr("Its effect on the mesh is not known.")}</Line>
        <Line label={tr("What to do")}><Owner items={todo} open={incident?.action ?? "check_power_antenna"} /></Line></>}
      </dl>
    </section>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt className="text-xs text-ink-2">{label}</dt><dd className="type-title text-lg tabular-nums">{children}</dd></div>;
}
function Measure({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0"><dt className="text-xs text-ink-2">{label}</dt><dd className="tabular-nums">{children}</dd></div>;
}

const LINK = "inline-flex min-h-8 items-center underline decoration-ink/30 underline-offset-2 hover:decoration-ink max-lg:min-h-11";

function Record({ n, report }: { n: Repeater; report: Report }) {
  const { mode, leaveNode } = useRoute();
  const expert = mode === "expert";
  const sections = useSections();
  const [file, retry] = useHistory();
  const pk = n.pk, now = report.meta.generated;
  const template = report.meta.node_link_template as string | undefined;
  const link = template ? template.replace("{pubkey}", encodeURIComponent(pk)) : null;
  const why = n.basis === "packets"
    ? tr`Last heard ${ago(n.gap_h)} ago; that silence spans ${fmt(n.expected_missing, 1)} of its typical gaps (measured in packets captured by the observers that usually hear it).`
    : n.basis === "advert-only" ? tr("No relay seen in the window, but a recent advert.") : tr("No evidence in the window.");
  const clock = clockOf(pk), check = bemeshOf(pk, report);
  const cutsOff = (n.cuts_off as string[] | undefined) || [];
  const incident = report.incidents?.items.find((i) => i.pk === pk && i.end === null);
  const out = isOut(n) && n.outage_start !== null;      // null: silent, not yet an outage
  const rec = file && file !== FAILED ? file.nodes?.[pk] : undefined;
  const todo = ownerChecklist(n as never, { action: out ? incident?.action : null, clock, settings: Object.keys(check?.checks ?? {}).filter((k) => check!.checks[k][0] === "warn" && k !== "clock"), heat: rec?.heatmap, outages: n.incidents30 ?? 0 });
  const place = areaName(n.area, report.areas), local = /^http/.test(location.protocol), paged = !!n.region, phone = n.type === "chat";
  const claimable = local && paged && !!report.meta.region.repeater_page && /repeater|room/.test(String(n.type));
  // the story of a silence already says it is rarely heard
  const tags = relayTags(n).slice(0, n.measurable === false && (isOut(n) || n.status === "uncertain") ? -1 : undefined);
  const range = (key: string, p: number) => (num(n, key) ? fmt(num(n, key), 1) + " km" : tr`never ${pct(p)}`);
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-8 text-sm">
      <div>
        <p className="text-xs text-ink-2">{place && <>{place} · </>}{phone ? tr("companion radio") + " · " : n.type === "room" && tr("room server") + " · "}<span className="font-key" title={pk}>{pk.slice(0, 8)}</span></p>
        {!phone && <p className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1" data-s={n.status}>
          <span className="flex min-w-0 items-start gap-2"><span className="mt-[5px] flex"><StatusMark status={stateOf(n).status} size={18} decorative /></span><b className="type-title text-xl">{stateOf(n).label}</b></span>
          {expert && <span className="text-ink-2">{tr("P(alive)")} <data value={String(n.p_alive)}>{fmt(n.p_alive, 3)}</data></span>}
        </p>}
        <p className="mt-2 text-base">{relayStory(n, now)}</p>
        {tags.length > 0 && <ul className="mt-2 grid gap-1 text-ink-2">{tags.map(([label, title]) => <li key={label}><b className="font-semibold text-ink">{label}</b> · {title}</li>)}</ul>}
        {out && <Outage n={n} incident={incident} now={now} ready={sections === "ready"} todo={todo} />}
        <div className="mt-4 flex flex-wrap items-center gap-3">{!phone && n.status !== "retired" && <Watch pk={pk} out={out} />}{paged && <Share n={n} />}
          {HAS_ASK && !phone && <Button size="touch" onClick={() => { leaveNode(); askAbout(pk); }}>{tr`Ask ${MERLE} about this repeater`}</Button>}</div>
        {!!n.articulation && !out && (
          <Note className="mt-5" tone="warning">
            <h3 className="font-semibold">{tr("The mesh depends on it")}</h3>
            <p>{cutsOff.length ? <>{tr`Without it, no path is known to: ${names(cutsOff)}.`}{" "}</> : null}
              <a className="underline" href="#map?fragile=1">{tr("See the weak points on the map")}</a></p>
          </Note>
        )}
      </div>

      {!phone && <section>
        <h3 className={H3}>{tr("Its activity")}</h3>
        <History n={n} file={file} retry={retry} />
        <dl className="mt-5 grid grid-cols-2 items-end gap-3 border-t border-grid pt-3 sm:grid-cols-4">
          {n.measurable !== false && <>
            <Fact label={tr("Available, last 7 days")}>{availOf(n, n.up7)}</Fact>
            <Fact label={tr("Last 30 days")}>{availOf(n, n.up30)}</Fact>
            <Fact label={out ? tr("Earlier outages, 30 days") : tr("Outages in 30 days")}>{n.incidents30 == null ? "—" : n.incidents30 - (rec?.incidents.some((i) => i.end === null) ? 1 : 0)}</Fact>
          </>}
          <Fact label={tr("Last relay seen")}>{n.last_relay ? duration(now - n.last_relay) : tr`none in ${report.meta.window_h} h`}</Fact>
        </dl>
        {n.spark && n.spark.some((v) => v > 0) && (
          <div className="mt-5">
            <h4 className="mb-2 font-semibold">{tr("Relays per hour (24 h)")}</h4>
            <LineChart x={n.spark.map((_, i) => now - (23 - i) * 3600)} series={[{ name: tr("Relays"), values: n.spark, color: "var(--data)", area: true }]}
              fmtX={(t) => new Date(t * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" })} height={120} table={false} />
          </div>
        )}
      </section>}

      {!out && !phone && todo.length > 0 && (
        <section>
          <h3 className={H3}>{tr("If this is your repeater")}</h3>
          <Owner items={todo} />
        </section>
      )}

      {claimable && <Described pk={pk} />}

      <section><h3 className={H3}>{tr("Its neighbours")}</h3><Neighbours pk={pk} report={report} /></section>

      {sections === "ready" ? <BemeshCheck check={check} /> : <SectionsNote />}
      {expert && <NodePackets pk={pk} />}

      <section>
        <h3 className={H3}>{tr("Follow it elsewhere")}</h3>
        <ul className="grid sm:grid-cols-2 sm:gap-x-6">
          {local && paged && <li><a className={LINK} href={PAGE[language()] + pk}>{tr("Its page, to share")}</a></li>}
          {local && paged && <li><a className={LINK} href={`/badge/${pk}.svg?lang=${language()}`}>{tr("Its state as a picture, for your site")}</a></li>}
          {local && n.area && <li><a className={LINK} href={`/api/v1/incidents.atom?area=${encodeURIComponent(n.area)}&lang=${language()}`}>{tr`Outage feed: ${place || n.area}`}</a></li>}
          <li><a className={LINK} href={`#heard?node=${pk}`}>{tr("Check who hears it, live")}</a></li>
          {link && <li><a className={LINK} href={link} target="_blank" rel="noopener noreferrer">{tr("Open in the analyzer ↗")}</a></li>}
          {local && !!(report.meta.region as { node_page?: boolean }).node_page && <li><a className={LINK} href={`${MINE[language()]}#key=${pk}`}>{tr("Is it yours? Hide it or erase its data")}</a></li>}
          {claimable && <li><a className={LINK} href={`${CLAIM[language()]}#key=${pk}`}>{tr("Is it yours? Describe it")}</a></li>}
        </ul>
      </section>

      <details open={expert}>
        <summary className="cursor-pointer font-semibold max-lg:py-2">{tr("All measurements")}</summary>
        <p className="font-key mt-2 text-xs break-all text-ink-2 select-all">{pk}</p>
        <p className="mt-2 text-xs text-ink-2">{why}</p>
        <dl className="mt-3 grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
          <Measure label={tr("Relays 1 h / 24 h")}>{fmt(n.relays_1h, 0)} / {compact(n.relays_24h)}</Measure>
          <Measure label={tr("Observers capturing it")}>{n.observers}</Measure>
          <Measure label={tr("Transmit index")}>{num(n, "tx_index") === null ? "—" : `${fmtS(num(n, "tx_index"), 1)} ±${fmt(1.96 * num(n, "tx_se")!, 1)} dB (${tr`${n.tx_links} links`})`}</Measure>
          <Measure label={tr("Observer SNR (naive)")}>
            {num(n, "naive_snr") === null ? "—" : fmt(num(n, "naive_snr"), 1) + " dB"}{" "}
            {num(n, "observer_bias") !== null && <span className="text-ink-2">({tr("Observer bias")} {fmtS(num(n, "observer_bias"), 1)} dB)</span>}
          </Measure>
          <Measure label={tr("Receive index (repeater-measured)")}>{num(n, "rx_index") === null ? "—" : `${fmtS(num(n, "rx_index"), 1)} dB (${tr`${n.rx_links} links`})`}</Measure>
          <Measure label={tr("Working link at 5 km")}>{num(n, "link5_p") == null ? "—" : pct(num(n, "link5_p"))}</Measure>
          <Measure label={tr("Open-path RF margin at 5 km")}>{num(n, "radio_margin_db") == null ? "—" : fmtS(num(n, "radio_margin_db"), 1) + " dB"}</Measure>
          <Measure label={tr("Range 50% / 90% · handheld 50%")}>{num(n, "tx_index") == null ? "—" : `${range("range50_km", 0.5)} / ${range("range90_km", 0.9)} · ${range("handheld50_km", 0.5)}`}</Measure>
          <Measure label={tr("Links / centrality / k-core")}>{String(n.degree)} / {fmt(num(n, "betweenness")! * 100, 1)} / {String(n.core)}</Measure>
          <Measure label={tr("TX duty 1 h / 24 h")}>{pct(num(n, "duty_1h"), 2)} / {pct(num(n, "duty_24h"), 2)}</Measure>
          <Measure label={tr("Last advert")}>{ago(n.last_advert_h)}</Measure>
          <Measure label={tr("Clock")}>{sections === "ready" ? <ClockCell clock={clock} /> : "…"}{clock && <div className="text-xs text-ink-2">{clockTitle(clock)}</div>}</Measure>
          <Measure label={tr("Identity")}>{String(n.id_source || "—")}</Measure>
          <Measure label={tr("Type")}>{String(n.type ?? "")}</Measure>
        </dl>
      </details>
    </div>
  );
}

function Name({ n }: { n: Repeater }) {
  const el = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => slideFrom(el.current, document.querySelector(`[data-name="${n.pk}"]`)?.getBoundingClientRect()), [n.pk]);
  return <span ref={el} className="inline-block">{n.name}</span>;
}

export function NodeSheet({ report = REPORT }: { report?: Report }) {
  const { node, view, mode, leaveNode } = useRoute();
  const atlas = useAtlas();
  // the sheet keeps its last repeater while it slides out
  const last = useRef<string | null>(null);
  if (node) last.current = node;
  const pk = node ?? last.current;
  // opened over the map: the sheet grows from the repeater's marker, where the reader's eye already is
  const from = useRef<{ pk: string; at: { x: number; y: number } | null } | null>(null);
  if (node && from.current?.pk !== node) from.current = { pk: node, at: surfaceOf(view, mode) === "map" ? atlas?.projectNode(node) ?? null : null };
  if (!node) from.current = null;

  // the map flies to the repeater and rings its links while the sheet is open
  useEffect(() => {
    if (!node) return;
    const engine = atlas?.atlas();
    engine?.focus(nodeOf(node) ? node : null);
    return () => engine?.focus(null);
  }, [node, atlas]);

  const n = pk ? nodeOf(pk) as Repeater | undefined : undefined;
  const desk = typeof matchMedia !== "function" || matchMedia("(min-width: 1024px)").matches;
  const title = n ? <Name key={n.pk} n={n} />
    : pk ? observerOf(pk)?.name || tr("Repeater not found") : "";
  return (
    <Sheet open={!!node} beside={desk && surfaceOf(view, mode) === "map"} onOpenChange={(open) => !open && leaveNode()} title={title} side={desk ? "right" : "bottom"} origin={from.current?.at}>
      {n ? <Record key={n.pk} n={n} report={report} /> : pk && <div className="grid justify-items-start gap-3 text-sm">
        <p className="font-key text-xs break-all text-ink-2">{pk}</p>
        <p>{observerOf(pk) ? tr("It is an observer: it listens to the network and is not followed as a repeater.") : tr("No repeater here has this key: it gave no sign of life for 7 days, or the key is incomplete.")}</p>
        <Button asChild size="touch"><a href="#repeaters">{tr("Search a repeater")}</a></Button>
        <a className={LINK} href={`#heard?node=${pk}`}>{tr("Check who hears it, live")}</a>
      </div>}
    </Sheet>
  );
}
