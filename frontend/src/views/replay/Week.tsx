// The last seven days under the map: how many followed repeaters were out, hour by hour. Picking or playing an hour
// draws the map as it was; the controls then sit on the black slab, with one way back to now.
import { useMemo } from "react";
import { ChevronLeft, ChevronRight, History, Pause, Play } from "lucide-react";
import { fmt } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { FAILED } from "@/lib/lazy";
import { useSections } from "@/lib/page";
import { outOf } from "@/lib/relays";
import type { Report } from "@/lib/report";
import { cn } from "@/design/cn";
import { LoadFailed } from "@/design/LoadFailed";
import { SectionsNote } from "@/design/SectionsNote";
import { TimeStrip, type StripHour } from "@/design/TimeStrip";
import { Button } from "@/design/ui/button";
import type { Replay } from "./useReplay";

export const hourName = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** The followed repeaters out at a past hour; null when nobody collected it. */
export function outAt(w: NonNullable<Report["hours"]>, ts: number): number | null {
  const i = (ts - w.t0) / 3600;
  return w.packets[i] === null ? null : w.out[i] ?? null;
}

type Run = { from: number; to: number; ts: number; label: string };
const part = (ts: number, o: Intl.DateTimeFormatOptions) => new Date(ts * 1000).toLocaleString(locale(), o);
/** "Wed 07:00 – 14:00", the second day named only when it is another one. */
export function span(from: number, to: number) {
  const [a, b] = [from, to].map((ts) => part(ts, { weekday: "short" })), [x, y] = [from, to].map((ts) => part(ts, { hour: "2-digit", minute: "2-digit" }));
  return `${a} ${x} – ${a === b ? "" : b + " "}${y}`;
}
const breaksOf = (report: Report) => (report.uptime as { breaks?: number[] } | undefined)?.breaks ?? [];

/** The whole hours only: the one under way is the present, which the page tells to the minute. `most` is the top of the
 *  strip. The rest compares, so it reads only the hours since the measurement rule last changed (from index `since`),
 *  and says nothing (`peak` -1) with under a day of them: `peak` the worst hour, `usual` the median one, `run` the
 *  stretch around the worst that stayed nearer to it than to the usual. */
export function weekHours(report: Report): { hours: StripHour[]; peak: number; most: number; usual: number; since: number; first: number | null; run?: Run } {
  const w = report.hours;
  if (!w) return { hours: [], peak: -1, most: 0, usual: 0, since: 0, first: null };
  const seen = w.out.slice(0, -1).map((_, i) => outAt(w, w.t0 + i * 3600)), most = Math.max(1, ...seen.map((v) => v ?? 0));
  const since = Math.max(0, ...breaksOf(report).map((ts) => Math.ceil((ts - w.t0) / 3600))), same = since && seen.length - since < 24 ? [] : seen.map((v, i) => (i < since ? null : v));
  const heard = same.filter((v) => v !== null).sort((a, b) => a - b), usual = heard[(heard.length - 1) >> 1] ?? 0;
  const peak = same.reduce<number>((p, v, i) => (v !== null && v > (same[p] ?? 0) ? i : p), -1), worst = same[peak] ?? 0, bad = (v?: number | null) => v != null && v >= (usual + worst) / 2;
  let run: Run | undefined;
  if (worst > usual) {
    let from = peak, to = peak;
    while (bad(same[from - 1])) from--;
    while (bad(same[to + 1])) to++;
    run = { from, to, ts: w.t0 + peak * 3600, label: tr`${worst} down, ${span(w.t0 + from * 3600, w.t0 + (to + 1) * 3600)}` };
  }
  return {
    peak, most, usual, since, run, first: seen.find((v) => v !== null) ?? null,
    hours: seen.map((v, i) => ({
      ts: w.t0 + i * 3600, value: v === null ? null : v / most, tone: ((same.length ? same[i] : v) ?? 0) > usual ? "data" : "quiet",
      label: v === null ? tr("nothing was collected during this hour") : [
        tr`${v} of ${w.known[i]} followed repeaters down`, w.started[i] > 0 && tr`${w.started[i]} just went silent`,
        w.relays[i] !== null && tr`${fmt(w.relays[i], 0)} relays`].filter(Boolean).join(" · "),
    })),
  };
}

const useWeek = (report: Report) => { const ready = useSections() === "ready"; return { ready, ...useMemo(() => weekHours(report), [report, ready]) }; };

/** A phone's first screen: the week in one low row, an hour to a tap. */
export function WeekLine({ report, replay }: { report: Report; replay: Replay }) {
  const { hours } = useWeek(report);
  // the record follows the app in the page: its place is kept until it is there
  return (
    <div className="mt-3 min-h-12 lg:hidden">
      {hours.length > 0 && <TimeStrip line label={tr("Followed repeaters down, hour by hour")} hours={hours} selected={replay.at} onPick={replay.pick} />}
    </div>
  );
}

/** `fold`: on a phone the strip waits until an hour is asked for; `line`: it stands higher up as a WeekLine until then. */
export function Week({ report, replay, fold, line, children }: { report: Report; replay: Replay; fold?: boolean; line?: boolean; children?: React.ReactNode }) {
  const { at, playing } = replay, { ready, hours, peak, most, usual, since, first, run } = useWeek(report), down = outOf(report.nodes).length;
  const breaks = breaksOf(report).map((ts) => ({ ts, label: tr("the measurement rule changed: do not compare before and after") }));
  const past = at !== null;
  const step = (by: number, label: string, Icon: typeof Play, off = false) => (
    <Button variant="slab" size="icon" className="max-lg:size-11 lg:size-9" aria-label={label} title={label} disabled={off} onClick={() => replay.step(by)}><Icon size={18} aria-hidden /></Button>
  );
  if (!hours.length) return (
    <div className="grid gap-4 lg:min-h-36">{ready ? <p className="text-sm text-ink-2">{tr("The record of the week is not in this report.")}</p> : <SectionsNote />}{children}</div>
  );
  return (
    <section aria-label={tr("The last 7 days")} className={cn("grid gap-x-6 gap-y-4 min-[74rem]:grid-cols-[11rem_minmax(0,1fr)]", children && "min-[90rem]:grid-cols-[11rem_minmax(0,1fr)_16rem]")}>
      {fold && !past && <Button size="touch" className="bg-surface px-3 max-[359px]:px-2 max-[359px]:text-xs lg:hidden" onClick={() => (peak < 0 ? replay.toggle() : replay.pick(hours[peak].ts))}><History size={16} aria-hidden />{peak < 0 ? tr("Replay the week") : tr("See the worst moment")}</Button>}
      {/* on a phone the player stays at hand, whatever the reader scrolls to */}
      <div className={cn("flex items-center self-start gap-x-4 gap-y-2 max-[359px]:gap-x-2 max-[74rem]:flex-wrap min-[74rem]:flex-col min-[74rem]:items-stretch", (fold || line) && !past && "max-lg:hidden",
        past && "-mx-3 rounded bg-slab p-3 text-on-slab max-lg:fixed max-lg:inset-x-2 max-lg:bottom-[calc(4rem+env(safe-area-inset-bottom)+var(--bubble,0px))] max-lg:z-20 max-lg:mx-0 max-lg:border max-lg:border-sun max-lg:py-2 sm:max-lg:right-auto sm:max-lg:w-[26rem] min-[74rem]:-my-1 min-[74rem]:py-2")}>
        <div className={cn("min-w-0 max-[74rem]:flex-1", past && "max-lg:flex max-lg:basis-full max-lg:flex-wrap max-lg:items-baseline max-lg:justify-between max-lg:gap-x-3")}>
          <h2 className={cn("text-xs font-semibold", past ? "text-on-slab" : "text-ink-2")} role={past ? "status" : undefined}>{past ? tr("You are looking at the past") : tr("The last 7 days")}</h2>
          <p className={cn("type-title text-base leading-snug tabular-nums", past && "whitespace-nowrap max-lg:text-sm")}>{past ? hourName(at) : tr("When was it unwell?")}</p>
        </div>
        {!past ? <div className="flex gap-1.5 min-[74rem]:flex-col">
          {peak >= 0 && <Button variant="solid" size="touch" className="px-3 lg:h-9" onClick={() => replay.pick(hours[peak].ts)}>{tr("See the worst moment")}</Button>}
          <Button size="touch" className="px-3 lg:h-9" onClick={replay.toggle}><Play size={16} aria-hidden />{tr("Replay the week")}</Button>
        </div> : <div className="flex items-center gap-1.5 max-[359px]:gap-0.5">
          {step(-1, tr("One hour earlier"), ChevronLeft)}
          <Button variant="slab" size="touch" className="px-3 max-sm:flex-1 lg:h-9 lg:flex-1" onClick={replay.toggle}>
            {playing ? <Pause size={16} aria-hidden /> : <Play size={16} aria-hidden />}<span className="max-lg:sr-only">{playing ? tr("Pause") : tr("Play")}</span>
          </Button>
          {step(1, tr("One hour later"), ChevronRight, replay.atEnd)}
        </div>}
        {past && <Button variant="solid" size="touch" className="max-lg:ml-auto max-[359px]:px-2 max-[359px]:text-xs lg:h-9" onClick={() => replay.pick(null)}>{tr("Back to now")}</Button>}
      </div>
      <div className={cn("min-w-0", (fold || line) && !past && "max-lg:hidden")}>
        {replay.gone !== null && <p role="status" className="mb-2 text-sm">{tr`The hour of this link, ${hourName(replay.gone)}, is no longer kept: only the last 7 days are. The map shows the present.`}</p>}
        <TimeStrip label={tr("Followed repeaters down, hour by hour")} hours={hours} breaks={breaks} selected={at} onPick={replay.pick}
          top={hours.some((h) => h.value) ? String(most) : undefined} run={run} usual={run && { value: usual / most, label: tr`usually ${usual}` }}
          rest={!hours.some((h) => h.value) ? tr("No followed repeater went down this week.") : peak < 0 ? tr`Repeaters down, hour by hour. Now: ${down}.`
            : since ? tr`Repeaters down, hour by hour. Now: ${down}. At worst since the rule changed: ${report.hours!.out[peak]}, ${hourName(hours[peak].ts)}.`
            : tr`Repeaters down, hour by hour. At worst ${most}, ${hourName(hours[peak].ts)}. A week ago: ${first ?? "—"}. Now: ${down}.`} />
        {past && replay.file === FAILED && <LoadFailed retry={replay.retry} />}
        {past && replay.file === null && <p className="text-sm">{tr("The availability record is served with the dashboard over http(s).")}</p>}
      </div>
      {children}
    </section>
  );
}
