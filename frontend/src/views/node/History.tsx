// A repeater's availability record, from history.json (history.py), fetched once, the first time a sheet
// opens: the last seven days hour by hour, then the days, the outages and when they happen.
import { useCallback, useEffect, useState } from "react";
import { duration } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { statusOf } from "@/lib/status";
import { avail, isOut, type Repeater } from "@/lib/relays";
import { useRoute } from "@/app/route";
import { cn } from "@/design/cn";
import { Loading, Note } from "@/design/States";
import { StatusMark } from "@/design/StatusMark";
import { LoadFailed } from "@/design/LoadFailed";
import { TimeStrip, type StripHour } from "@/design/TimeStrip";
import { FAILED, lazyFile, type Failed } from "@/lib/lazy";

/** `last`: the last sign of life before it, when known; `start`: when it was declared, later. */
type Outage = { start: number; last?: number | null; end: number | null; worst: string };
export type NodeRecord = { days: (number | null)[]; hours: string; heatmap: string; incidents: Outage[]; measurable?: boolean };
export type HistoryFile = { generated: number; since: number; day0: string; tz: string; breaks?: number[]; nodes: { [pk: string]: NodeRecord } };

export const record = lazyFile<HistoryFile>("history.json");
/** Forget the record (a newer report came in, or a test starts over). */
export const resetHistory = record.reset;

export function useHistory() {
  const [file, setFile] = useState<HistoryFile | null | undefined | Failed>(undefined);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  useEffect(() => {
    let live = true;
    record.load().then((H) => live && setFile(H));
    return () => { live = false; };
  }, [attempt]);
  return [file, retry] as const;
}

// the taller the better, so the strip reads without its colours
const HOUR: { [c: string]: [status: string, value: number, tone: StripHour["tone"]] } = {
  U: ["up", 1, "good"], Q: ["uncertain", 0.6, "warning"], L: ["likely-down", 0.3, "serious"], D: ["down", 0.12, "critical"], I: ["idle", 0.6, "data"],
};
const dayTone = (v: number | null) => (v === null || v === undefined ? "none" : v >= 0.99 ? "ok" : v >= 0.5 ? "part" : "bad");
const TONE_BG = { ok: "bg-good", part: "bg-warning", bad: "bg-critical", none: "bg-[var(--ink-3)]" };
const dayLabel = (iso: string, opts: Intl.DateTimeFormatOptions = { weekday: "short", day: "numeric", month: "short" }) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString(locale(), opts);

function Days({ days, day0 }: { days: (number | null)[]; day0: string }) {
  const base = new Date(`${day0}T12:00:00`);
  const iso = (i: number) => { const d = new Date(base); d.setDate(base.getDate() + i); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  const key = (tone: keyof typeof TONE_BG, label: string) => (
    <span className="inline-flex items-center gap-1.5"><i className={cn("inline-block w-3", tone === "none" ? "h-0.5" : "h-2.5", TONE_BG[tone])} />{label}</span>
  );
  return (
    <>
      <ol aria-label={tr("Availability per day over 30 days")} className="grid h-11 grid-cols-[repeat(30,minmax(0,1fr))] items-end gap-0.5">
        {days.map((v, i) => {
          const text = `${dayLabel(iso(i))}: ${v === null ? tr("no record") : avail(v)}`;
          const tone = dayTone(v);
          return (
            <li key={i} title={text} className={cn(TONE_BG[tone], tone === "none" && "w-2/5 justify-self-center")}
              style={{ height: tone === "none" ? 2 : `max(2px, ${(v ?? 0) * 100}%)` }}><span className="sr-only">{text}</span></li>
          );
        })}
      </ol>
      <div className="mt-1 flex justify-between text-xs text-ink-2"><span>{dayLabel(iso(0), { day: "numeric", month: "short" })}</span><span>{tr("today")}</span></div>
      <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-ink-2">
        <span>{tr("Bar height: share of the day in service")}</span>
        {key("ok", tr("99% or more"))}{key("part", tr("50 to 99%"))}{key("bad", tr("under 50%"))}{key("none", tr("no record"))}
      </div>
    </>
  );
}

const ROW = "grid grid-cols-[4.2em_repeat(24,minmax(0,1fr))] items-center gap-px";
// a tick every six hours
const cellClass = (h: number) => cn("h-[11px] bg-surface-2", h % 6 === 0 && h > 0 && "shadow-[-1px_0_0_var(--axis)]");

function Heat({ heat }: { heat: string }) {
  const name = (k: number) => new Date(2026, 0, 5 + k, 12).toLocaleDateString(locale(), { weekday: "short" });   // a Monday
  return (
    <div role="img" aria-label={tr("Share of time down by weekday and hour, last 28 days")} className="grid gap-0.5">
      {Array.from({ length: 7 }, (_, k) => (
        <div key={k} className={ROW}>
          <span className="overflow-hidden whitespace-nowrap text-2xs leading-tight text-ink-2">{name(k)}</span>
          {[...heat.slice(k * 24, k * 24 + 24)].map((c, h) => c === "."
            ? <i key={h} className={cellClass(h)} />
            : <i key={h} className={cn(cellClass(h), "bg-critical")} style={{ opacity: (0.12 + 0.88 * Number(c) / 9).toFixed(2) }} />)}
        </div>
      ))}
      <div className={ROW}>{[0, 6, 12, 18].map((h) => <b key={h} className="row-start-1 text-2xs font-normal text-ink-2" style={{ gridColumn: h + 2 }}>{h} h</b>)}</div>
    </div>
  );
}

const H4 = "mt-5 mb-2 text-sm font-semibold";

export function History({ n, file, retry }: { n: Repeater; file: HistoryFile | null | undefined | Failed; retry(): void }) {
  const { mode } = useRoute();
  if (file === undefined) return <Loading rows={2}>{tr("Loading the availability record…")}</Loading>;
  if (file === FAILED) return <LoadFailed retry={retry} />;
  const h = file?.nodes?.[n.pk];
  if (!file || !h) return <p className="text-sm text-ink-2">{file ? tr("No availability record for this repeater yet.") : tr("The availability record is served with the dashboard over http(s).")}</p>;
  const last = Math.floor(file.generated / 3600);
  const rare = h.measurable === false;     // no silence of its own proves an outage
  const hours = [...h.hours].map((c, i): StripHour => {
    const [status, value, tone] = HOUR[rare && /[LD]/.test(c) ? "Q" : c] ?? [null, null, undefined];
    return { ts: (last - h.hours.length + 1 + i) * 3600, value, tone, label: status ? statusOf(status).label : tr("not known") };
  });
  const inc = h.incidents.slice().reverse();
  const item = (i: Outage) => {
    const began = i.last ?? i.start, len = duration((i.end ?? file.generated) - began);
    return (
      <li key={i.start} className="flex flex-wrap items-baseline gap-x-2">
        {!rare && <span className="self-center"><StatusMark status={i.worst} decorative /></span>}
        <b>{new Date(began * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</b>
        <span className="text-ink-2">{i.end === null ? tr`silent for ${len}, not back yet` : tr`silent for ${len}`}{!rare && ` · ${statusOf(i.worst).label}`}</span>
      </li>
    );
  };
  const young = (file.generated - file.since) / 86400 < 30;
  return (
    <div className="text-sm">
      <TimeStrip label={tr("Hour by hour, last 7 days")} hours={hours} breaks={(file.breaks || []).map((ts) => ({ ts, label: tr("the measurement rule changed: do not compare before and after") }))}
        rest={rare ? tr("Heard too rarely to measure its outages: gaps are ordinary.") : tr("The taller the bar, the surer it was working. Point at an hour to read it.")} />
      {/* heard too rarely: no silence on record proves nothing */}
      {(inc.length > 0 || !rare) && <h4 className={H4}>{tr("Silences of the last 30 days")}</h4>}
      {!inc.length ? !rare && <p className="text-ink-2">{isOut(n) ? tr("No outage of 30 minutes or more before this one in 30 days.") : tr("No outage of 30 minutes or more in 30 days.")}</p> : (
        <>
          <ol className="grid gap-1.5">{inc.slice(0, 5).map(item)}</ol>
          {inc.length > 5 && (
            <details className="mt-2"><summary className="cursor-pointer text-ink-2 max-lg:py-2">{tr`Earlier: ${inc.length - 5}`}</summary>
              <ol className="mt-1 grid gap-1.5">{inc.slice(5).map(item)}</ol></details>
          )}
        </>
      )}
      <details className="mt-4" open={mode === "expert"}>
        <summary className="cursor-pointer font-semibold max-lg:py-2">{tr("Day by day, and when outages happen")}</summary>
        {young && <Note tone="warning" className="my-3">{tr`The record started on ${new Date(file.since * 1000).toLocaleDateString(locale(), { day: "numeric", month: "long" })} and fills in over time.`}</Note>}
        <div className="mt-3"><Days days={h.days} day0={file.day0} /></div>
        <div className="mt-5"><Heat heat={h.heatmap} /></div>
        <p className="mt-2 text-xs text-ink-2">{tr("Darker: down more often at that time over the last 28 days. Times in Brussels.")}</p>
      </details>
    </div>
  );
}
