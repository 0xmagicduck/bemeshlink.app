// The Simple home: is the network well, what is wrong first, where and since when, over the map; at its foot the
// week hour by hour and three figures. A phone reads the verdict, the week in one row, the map, then the outages. While an hour of the past is shown, the panel tells that hour instead.
import { m } from "motion/react";
import { SHELL, FIRST_PAINT, useReport } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { VERDICTS, provinces, sentence, stuckLine, stuckPairs, trafficOf, verdict, worstLine } from "@/lib/outages";
import { areaName, byImportance, fell, outOf, statusAt } from "@/lib/relays";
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
import { Week, WeekLine, hourName, outAt } from "@/views/replay/Week";

const SHOWN = 4;
const whole = (n: number) => fmt(n, 0);
const LINK = "inline-flex min-h-11 items-center text-sm font-semibold underline decoration-ink/30 underline-offset-4 hover:decoration-ink lg:min-h-9";

/** Repeaters that fell silent: the state, the name, the place, since when. */
function Silent({ report, title, rows, now, past }: { report: Report; title: string; rows: { pk: string; since: number; status?: string }[]; now: number; past?: boolean }) {
  const { openNode } = useRoute();
  return (
    // a phone and a short screen keep the first two, so that the ways on below them show without scrolling
    <section data-nosnippet className="max-lg:[&_li:nth-child(n+3)]:hidden lg:[@media(max-height:920px)]:[&_li:nth-child(n+3)]:hidden">
      <h2 className="mb-1 text-xs font-semibold text-ink-2">{title}</h2>
      <List label={title}>
        {rows.map(({ pk, since, status }) => (
          <ListRow key={pk} mark={<StatusMark status={status ?? statusAt(pk)} size={14} />} title={nameOf(pk)} meta={areaName(nodeOf(pk)?.area as string, report.areas) || undefined}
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
  const nowhere = out.length - rows.reduce((n, r) => n + r.n, 0);   // so that the list adds up to the outages
  if (!rows.length) return null;
  return (
    <section>
      <h2 className="mb-2 text-xs font-semibold text-ink-2">{tr("Outages by province")}</h2>
      <ul className="flex flex-wrap gap-1.5">
        {rows.map((r) => (
          <li key={r.code}>
            <a href={`#incidents?area=${r.code}`} className="flex min-h-11 items-center gap-1.5 rounded border border-[var(--rule-2)] px-2.5 text-sm hover:border-ink hover:bg-surface-2 lg:min-h-7 lg:px-2 lg:text-xs">
              {areaName(r.code, report.areas)}{" "}
              {r.n > 0 && <b className="tabular-nums">{r.n}{" "}<span className="sr-only">{tr("down")}</span></b>}
              {r.flow !== null && r.flow < 0.6 && <span className="text-xs text-ink-2">{tr`traffic at ${pct(r.flow)}`}</span>}
            </a>
          </li>
        ))}
        {nowhere > 0 && <li className="flex min-h-11 items-center gap-1.5 px-1 text-sm text-ink-2 lg:min-h-7 lg:text-xs">{tr("No position in Belgium")} <b className="tabular-nums">{nowhere}</b></li>}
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
  const s = report.summary, level = verdict(report), worst = worstLine(report);
  if (!s) return <Verdict>{tr("No summary in this report.")}</Verdict>;
  const [label, status] = VERDICTS[level] ?? VERDICTS.warn;
  return (
    <>
      <Verdict status={status} level={level}>{label()}</Verdict>
      <p data-testid="home-sentence" className="mt-2 text-sm text-pretty">
        {worst && <><a href="#incidents?key=1" className="font-semibold underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{worst}</a>{" "}</>}
        <span className={worst ? "max-lg:hidden" : undefined}>{sentence(report)}</span></p>
    </>
  );
}

/** Who the packets come from, as render.py painted it (_home_credits). */
function DataFrom() {
  if (!SHELL.credits) return null;
  const [before, after] = tr("Data: {0}").split("{0}");
  return (
    <p data-testid="home-credits" className="mt-2 text-sm">{before}
      {SHELL.credits.map(({ href, label }, i) => <span key={href}>{i > 0 && ", "}<a href={href} target="_blank" rel="noopener" className={LINK}>{label}</a></span>)}{after}</p>
  );
}

/** What this site is and the pages beside it, on the national site, as render.py painted it (_home_about). */
function About() {
  if (!SHELL.about) return null;
  return (
    <section data-testid="home-about">
      <h2 className="mb-1 text-xs font-semibold text-ink-2">{tr("What this site shows")}</h2>
      <p className="text-sm text-pretty">{tr("BeMeshLink is the live map and health report of the Belgian MeshCore network, a LoRa radio mesh run by volunteers. It shows which repeaters are up, where there is radio coverage and what is down, from the packets that observers receive.")}</p>
      <ul className="mt-1 flex flex-wrap gap-x-4">{SHELL.about.map(({ href, label }) => <li key={href}><a href={href} className={LINK}>{label}</a></li>)}</ul>
    </section>
  );
}

/** What to look at, and the ways on. */
function Next({ report }: { report: Report }) {
  const out = outOf(report.nodes), now = report.meta.generated, fresh = out.filter((n) => now - fell(n) < 86400).length, stuck = stuckPairs(report)[0];
  return (
    <div className="grid gap-5">
      {!!report.summary && out.length > 0 && (
        <div>
          <Silent report={report} title={tr("The outages that matter most")} now={now} rows={byImportance(out).slice(0, SHOWN).map((n) => ({ pk: n.pk, since: fell(n) }))} />
          <p className="mt-1 flex flex-wrap items-center gap-x-3 text-sm text-ink-2"><a href="#incidents" className={`${LINK} text-ink`}>{out.length > SHOWN ? tr`See all ${out.length} outages` : tr("Outages in detail")}</a>
            {fresh > 0 && tr`${fresh} in the last 24 hours`}</p>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button asChild variant="solid" className="max-lg:h-11"><a href="#map?reach=1">{tr("Can I connect here?")}</a></Button>
        <Button asChild className="max-lg:h-11"><a href="#heard">{tr("Am I heard?")}</a></Button>
      </div>
      {stuck && (
        <section>
          <h2 className="mb-1 text-xs font-semibold text-ink-2">{tr("Where it gets stuck")}</h2>
          <p className="text-sm text-pretty"><a href={`#incidents?tab=between&area=${stuck.from}`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{stuckLine(report, stuck)}</a></p>
        </section>
      )}
      <Places report={report} out={out} />
      <AiNote generated={now} />
      <About />
    </div>
  );
}

function Then({ report, replay }: { report: Report; replay: Replay }) {
  const at = replay.at!, w = report.hours!, i = (at - w.t0) / 3600;
  const out = outAt(w, at), fresh = (replay.past?.out || []).filter((x) => x.since > at - 86400);
  return (
    <>
      <Verdict>{hourName(at)}</Verdict>
      <p className="mt-2 text-sm">{out === null ? tr("Nothing was collected during this hour: the state shown is the last one known.")
        : tr`${out} of ${w.known[i]} followed repeaters were down.`}{" "}
        {replay.past ? tr("The map shows every repeater as it was then.") : (replay.file === FAILED || replay.file === null) && tr("The map still shows the present.")}</p>
      {!replay.past ? replay.file !== FAILED && replay.file !== null && <div className="mt-4"><Loading rows={3}>{tr("Loading the availability record…")}</Loading></div>
        : fresh.length ? <div className="mt-4"><Silent report={report} title={tr("Went silent in the 24 hours before")} now={at} past
          rows={fresh.slice(0, SHOWN + 1).map((x) => ({ ...x, status: replay.past!.codes[x.pk]?.toUpperCase() === "D" ? "down" : "likely-down" }))} /></div>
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
      <Ground low past={past && !!replay.past}
        lead={
          <section aria-labelledby="home-title">
            <p className="flex items-baseline justify-between gap-3 text-xs text-ink-2"><b className="type-title text-sm text-ink">{SHELL.region || placeName(report.meta.region)}</b>
              <a href="#join" className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{tr("New here? What is MeshCore?")}</a></p>
            {past ? <Then report={report} replay={replay} /> : <Now report={report} />}
            <DataFrom />
            {!past && <WeekLine report={report} replay={replay} />}
          </section>
        }
        rest={past ? undefined : <Next report={report} />}
        foot={<Week line report={report} replay={replay}><div className={past ? "invisible max-lg:hidden min-[74rem]:col-span-full min-[90rem]:col-span-1" : "contents"}><Figures report={report} /></div></Week>} />
    </m.div>
  );
}
