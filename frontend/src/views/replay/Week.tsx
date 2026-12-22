// The last seven days under the map: how many followed repeaters were out, hour by hour. Picking or playing an hour
// draws the map as it was; the controls then sit on the black slab, with one way back to now.
import { useMemo } from "react";
import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import { fmt } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { FAILED } from "@/lib/lazy";
import { useSections } from "@/lib/page";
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

/** The whole hours only: the one under way is the present, which the page tells to the minute. */
export function weekHours(report: Report): { hours: StripHour[]; peak: number } {
  const w = report.hours;
  if (!w) return { hours: [], peak: -1 };
  const seen = w.out.slice(0, -1).map((_, i) => outAt(w, w.t0 + i * 3600)), most = Math.max(1, ...seen.map((v) => v ?? 0));
  return {
    peak: seen.reduce<number>((p, v, i) => (v !== null && v > (seen[p] ?? 0) ? i : p), -1),
    hours: seen.map((v, i) => ({
      ts: w.t0 + i * 3600, value: v === null ? null : v / most,
      label: v === null ? tr("nothing was collected during this hour") : [
        tr`${v} of ${w.known[i]} followed repeaters out`, w.started[i] > 0 && tr`${w.started[i]} just went silent`,
        w.relays[i] !== null && tr`${fmt(w.relays[i], 0)} relays`].filter(Boolean).join(" · "),
    })),
  };
}

/** `fold`: on a phone the strip waits until an hour is asked for. */
export function Week({ report, replay, fold, children }: { report: Report; replay: Replay; fold?: boolean; children?: React.ReactNode }) {
  const { at, playing } = replay, ready = useSections() === "ready";
  const { hours, peak } = useMemo(() => weekHours(report), [report, ready]);
  const breaks = ((report.uptime as { breaks?: number[] } | undefined)?.breaks || [])
    .map((ts) => ({ ts, label: tr("the measurement rule changed: do not compare before and after") }));
  const past = at !== null, variant = past ? "slab" : "plain";
  const step = (by: number, label: string, Icon: typeof Play, off = false) => (
    <Button variant={variant} size="icon" className="max-lg:size-11 lg:size-9" aria-label={label} title={label} disabled={off} onClick={() => replay.step(by)}><Icon size={18} aria-hidden /></Button>
  );
  if (!hours.length) return (
    <div className="grid gap-4 lg:min-h-36">{ready ? <p className="text-sm text-ink-2">{tr("The record of the week is not in this report.")}</p> : <SectionsNote />}{children}</div>
  );
  return (
    <section aria-label={tr("The last 7 days")} className={cn("grid gap-x-6 gap-y-4 min-[74rem]:grid-cols-[11rem_minmax(0,1fr)]", children && "min-[90rem]:grid-cols-[11rem_minmax(0,1fr)_16rem]")}>
      {fold && !past && <Button size="touch" className="bg-surface px-3 max-[359px]:px-2 max-[359px]:text-xs lg:hidden" onClick={replay.toggle}><Play size={16} aria-hidden />{tr("Replay the week")}</Button>}
      {/* on a phone the player stays at hand, whatever the reader scrolls to */}
      <div className={cn("flex items-center self-start gap-x-4 gap-y-2 max-[359px]:gap-x-2 max-[74rem]:flex-wrap min-[74rem]:flex-col min-[74rem]:items-stretch", fold && !past && "max-lg:hidden",
        past && "-mx-3 rounded bg-slab p-3 text-on-slab max-lg:fixed max-lg:inset-x-2 max-lg:bottom-[calc(4rem+env(safe-area-inset-bottom)+var(--bubble,0px))] max-lg:z-20 max-lg:mx-0 max-lg:border max-lg:border-sun max-lg:py-2 sm:max-lg:right-auto sm:max-lg:w-[26rem] min-[74rem]:-my-1 min-[74rem]:py-2")}>
        <div className={cn("min-w-0 max-[74rem]:flex-1", past && "max-lg:flex max-lg:basis-full max-lg:flex-wrap max-lg:items-baseline max-lg:justify-between max-lg:gap-x-3")}>
          <h2 className={cn("text-xs font-semibold", past ? "text-on-slab" : "text-ink-2")} role={past ? "status" : undefined}>{past ? tr("You are looking at the past") : tr("The last 7 days")}</h2>
          <p className={cn("type-title text-base leading-snug tabular-nums", past && "whitespace-nowrap max-lg:text-sm")}>{past ? hourName(at) : tr("When was it unwell?")}</p>
        </div>
        <div className={cn("flex items-center gap-1.5 max-[359px]:gap-0.5", !past && "max-sm:order-3 max-sm:w-full")}>
          {step(-1, tr("One hour earlier"), ChevronLeft)}
          <Button variant={variant} size="touch" className="px-3 max-sm:flex-1 lg:h-9 lg:flex-1" onClick={replay.toggle}>
            {playing ? <Pause size={16} aria-hidden /> : <Play size={16} aria-hidden />}<span className={past ? "max-lg:sr-only" : undefined}>{playing ? tr("Pause") : past ? tr("Play") : tr("Replay")}</span>
          </Button>
          {step(1, tr("One hour later"), ChevronRight, replay.atEnd)}
        </div>
        {past && <Button variant="solid" size="touch" className="max-lg:ml-auto max-[359px]:px-2 max-[359px]:text-xs lg:h-9" onClick={() => replay.pick(null)}>{tr("Back to now")}</Button>}
      </div>
      <div className={cn("min-w-0", fold && !past && "max-lg:hidden")}>
        {replay.gone !== null && <p role="status" className="mb-2 text-sm">{tr`The hour of this link, ${hourName(replay.gone)}, is no longer kept: only the last 7 days are. The map shows the present.`}</p>}
        <TimeStrip label={tr("Followed repeaters out, hour by hour")} hours={hours} breaks={breaks} selected={at} onPick={replay.pick}
          rest={peak < 0 ? undefined : tr`Followed repeaters out, hour by hour. At most ${report.hours!.out[peak]}, ${hourName(hours[peak].ts)}.`} />
        {past && replay.file === FAILED && <LoadFailed retry={replay.retry} />}
        {past && replay.file === null && <p className="text-sm">{tr("The availability record is served with the dashboard over http(s).")}</p>}
      </div>
      {children}
    </section>
  );
}
