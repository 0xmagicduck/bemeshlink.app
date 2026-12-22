// The Simple home: is the network well, what fell silent, where and since when, over the map; at its foot the
// week hour by hour and three figures. While an hour of the past is shown, the panel tells that hour instead.
import { m } from "motion/react";
import { SHELL, FIRST_PAINT, useReport } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { provinces, sentence, trafficOf } from "@/lib/outages";
import { areaName, fell, outOf } from "@/lib/relays";
import { nameOf, nodeOf, placeName, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Button } from "@/design/ui/button";
import { DUR, EASE } from "@/design/motion";
import { Figure } from "@/design/Figure";
import { List, ListRow } from "@/design/List";
import { Since } from "@/design/Since";
import { StatusMark } from "@/design/StatusMark";
import { Loading } from "@/design/States";
import { FAILED } from "@/lib/lazy";
import { AiNote } from "@/views/ask/AiNote";
import { Ground } from "@/views/replay/Ground";
import { useReplay, type Replay } from "@/views/replay/useReplay";
import { Week, hourName, outAt } from "@/views/replay/Week";

const SHOWN = 4;
const LEVEL = {
  ok: [() => tr("The network is working well"), "up"],
  warn: [() => tr("The network is working, with some problems"), "uncertain"],
  bad: [() => tr("The network is badly disrupted"), "down"],
} as const;
const whole = (n: number) => fmt(n, 0);
const LINK = "inline-flex min-h-11 items-center text-sm font-semibold underline decoration-ink/30 underline-offset-4 hover:decoration-ink lg:min-h-9";

/** Repeaters that fell silent: the state, the name, the place, since when. */
function Silent({ report, title, rows, now, past }: { report: Report; title: string; rows: { pk: string; since: number; status?: string }[]; now: number; past?: boolean }) {
  const { openNode } = useRoute();
  return (
    // a short screen keeps the two latest, so that the ways on below them show without scrolling
    <section className="mt-4 lg:[@media(max-height:820px)]:[&_li:nth-child(n+3)]:hidden">
      <h2 className="mb-1 text-xs font-semibold text-ink-2">{title}</h2>
      <List label={title}>
        {rows.map(({ pk, since, status }) => (
          <ListRow key={pk} mark={<StatusMark status={status ?? nodeOf(pk)?.status} size={14} />} title={nameOf(pk)} meta={areaName(nodeOf(pk)?.area as string, report.areas) || undefined}
            trailing={<><small className="text-xs text-ink-2">{tr("since")}</small> <Since ts={since} now={now} past={past} /></>} onOpen={() => openNode(pk)} />
        ))}
      </List>
    </section>
  );
}

/** Where it goes wrong: the provinces with outages, and those that relay far less than usual. */
function Places({ report, out }: { report: Report; out: { [key: string]: unknown }[] }) {
  const rows = provinces(report).map((code) => ({ code, n: out.filter((x) => x.area === code).length, flow: trafficOf(report, code) }))
    .filter((r) => r.n || (r.flow !== null && r.flow < 0.6)).sort((a, b) => b.n - a.n);
  if (!rows.length) return null;
  return (
    <section>
      <h2 className="mb-2 text-xs font-semibold text-ink-2">{tr("Outages by province")}</h2>
      <ul className="flex flex-wrap gap-1.5">
        {rows.map((r) => (
          <li key={r.code}>
            <a href={`#incidents?area=${r.code}`} className="flex min-h-11 items-center gap-1.5 rounded border border-[var(--rule-2)] px-2.5 text-sm hover:border-ink hover:bg-surface-2 lg:min-h-7 lg:px-2 lg:text-xs">
              {areaName(r.code, report.areas)}{" "}
              {r.n > 0 && <b className="tabular-nums">{r.n}{" "}<span className="sr-only">{tr("out")}</span></b>}
              {r.flow !== null && r.flow < 0.6 && <span className="text-xs text-ink-2">{tr`traffic at ${pct(r.flow)}`}</span>}
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

const Verdict = ({ status, level, children }: { status?: string; level?: string; children: React.ReactNode }) => (
  <h1 id="home-title" data-level={level} className="type-place mt-2 flex gap-2.5 text-xl leading-[1.1]">
    {status && <span className="mt-0.5 shrink-0"><StatusMark status={status} size={24} decorative /></span>}
    <span data-testid="home-state" className="min-w-0 text-balance">{children}</span>
  </h1>
);

function Now({ report }: { report: Report }) {
  const s = report.summary, out = outOf(report.nodes), now = report.meta.generated;
  const [label, status] = LEVEL[s?.level ?? "warn"] ?? LEVEL.warn;
  if (!s) return <Verdict>{tr("No summary in this report.")}</Verdict>;
  return (
    <>
      <Verdict status={status} level={s.level}>{label()}</Verdict>
      <p data-testid="home-sentence" className="mt-2 text-sm text-pretty">{sentence(report)}</p>
      {out.length > 0 && (
        <>
          <Silent report={report} title={tr("Latest to go silent")} now={now} rows={out.slice(0, SHOWN).map((n) => ({ pk: n.pk, since: fell(n) }))} />
          <a href="#incidents" className={`${LINK} mt-1`}>{out.length > SHOWN ? tr`See all ${out.length} outages` : tr("Outages in detail")}</a>
        </>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button asChild variant="solid" className="max-lg:h-11"><a href="#map?reach=1">{tr("Can I connect here?")}</a></Button>
        <Button asChild className="max-lg:h-11"><a href="#heard">{tr("Am I heard?")}</a></Button>
      </div>
    </>
  );
}

function Then({ report, replay }: { report: Report; replay: Replay }) {
  const at = replay.at!, w = report.hours!, i = (at - w.t0) / 3600;
  const out = outAt(w, at), fresh = (replay.past?.out || []).filter((x) => x.since > at - 86400);
  return (
    <>
      <Verdict>{hourName(at)}</Verdict>
      <p className="mt-2 text-sm">{out === null ? tr("Nothing was collected during this hour: the state shown is the last one known.")
        : tr`${out} of ${w.known[i]} followed repeaters were out.`}{" "}
        {replay.past ? tr("The map shows every repeater as it was then.") : (replay.file === FAILED || replay.file === null) && tr("The map still shows the present.")}</p>
      {!replay.past ? replay.file !== FAILED && replay.file !== null && <div className="mt-4"><Loading rows={3}>{tr("Loading the availability record…")}</Loading></div>
        : fresh.length ? <Silent report={report} title={tr("Went silent in the 24 hours before")} now={at} past
          rows={fresh.slice(0, SHOWN + 1).map((x) => ({ ...x, status: replay.past!.codes[x.pk]?.toUpperCase() === "D" ? "down" : "likely-down" }))} />
          : <p className="mt-4 text-sm">{tr("None of them went silent in the 24 hours before.")}</p>}
      <a href={`#incidents?at=${at}`} className={`${LINK} mt-1`}>{tr("Every outage of that hour")}</a>
    </>
  );
}

function Readout({ label, note, children }: { label: string; note: string; children: React.ReactNode }) {
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] content-start items-center gap-x-3 border-grid max-sm:border-t max-sm:py-3 min-[90rem]:not-first:border-t min-[90rem]:not-first:pt-2">
      <dt className="text-xs font-semibold text-ink-2">{label}</dt>
      <dd className="type-title row-span-2 text-lg leading-tight whitespace-nowrap">{children}</dd>
      <dd className="text-xs text-ink-2">{note}</dd>
    </div>
  );
}

/** The three figures render.py painted first. */
function Figures({ report }: { report: Report }) {
  const s = report.summary, people = s?.coverage_people != null, rare = Number(s?.repeaters_rarely_heard || 0);
  const usual = (report.traffic as { baseline_kind?: string } | undefined)?.baseline_kind !== "window-mean";
  return (
    <dl className="grid sm:gap-x-8 sm:gap-y-2 sm:grid-cols-3 min-[74rem]:col-span-full min-[90rem]:col-span-1 min-[90rem]:grid-cols-1">
      <Readout label={tr("Followed repeaters up")} note={rare ? tr`${rare} others rarely heard` : ""}>
        <Figure value={s?.repeaters_followed_up as number ?? s?.repeaters_up} format={whole} data-testid="home-figure" />
        <small className="text-sm font-normal text-ink-2"> / <Figure value={s?.repeaters_followed as number ?? s?.repeaters_in_service} format={whole} data-testid="home-figure" /></small>
      </Readout>
      <Readout label={people || !s ? tr("Residents covered") : tr("Estimated coverage")} note={s ? tr("In the street, by the radio model") : ""}>
        <Figure value={people ? s?.coverage_people : s?.coverage_share} format={(v) => pct(v)} data-testid="home-figure" />
      </Readout>
      <Readout label={tr("Relayed traffic")} note={s?.flow_ratio == null ? tr("Not enough past days to compare") : usual ? tr("Of its usual level at these hours") : tr("Of the mean of the day")}>
        <Figure value={s?.flow_ratio as number | null} format={(v) => pct(v)} data-testid="home-figure" />
      </Readout>
    </dl>
  );
}

export function Home({ report: given }: { report?: Report }) {
  // the live feed may swap in a newer report: the figures then glide to its values
  const current = useReport(), report = given ?? current;
  const replay = useReplay(report), past = replay.at !== null && !!report.hours;
  return (
    // the server painted the same text: only a page without that first paint settles in
    <m.div className="lg:absolute lg:inset-0" {...(FIRST_PAINT ? {} : { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 }, transition: { duration: DUR.slow, ease: EASE } })}>
      <Ground past={past && !!replay.past}
        lead={
          <section aria-labelledby="home-title">
            <p className="flex items-baseline justify-between gap-3 text-xs text-ink-2"><b className="type-title text-sm text-ink">{SHELL.region || placeName(report.meta.region)}</b>
              <a href="#join" className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{tr("New here? What is MeshCore?")}</a></p>
            {past ? <Then report={report} replay={replay} /> : <Now report={report} />}
          </section>
        }
        rest={past ? undefined : <div className="grid gap-5"><Places report={report} out={outOf(report.nodes)} /><AiNote generated={report.meta.generated} /></div>}
        foot={<Week report={report} replay={replay}><div className={past ? "invisible max-lg:hidden min-[74rem]:col-span-full min-[90rem]:col-span-1" : "contents"}><Figures report={report} /></div></Week>} />
    </m.div>
  );
}
