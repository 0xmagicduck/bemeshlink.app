// A repeater's availability record: history.json (history.py, about 50 KB) is fetched once, the first
// time a sheet opens. Days, hours of the last week, outages and when they happen (old 70-node.js).
import { useCallback, useEffect, useState } from "react";
import { fmt, pct } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { statusOf } from "@/lib/status";
import { useRoute } from "@/app/route";
import { cn } from "@/design/cn";
import { Loading } from "@/design/States";
import { StatusMark } from "@/design/StatusMark";
import { LoadFailed } from "@/design/LoadFailed";
import { Note } from "@/design/States";
import { FAILED, lazyFile, type Failed } from "@/lib/lazy";

type Incident = { start: number; last?: number | null; end: number | null; worst: string };
type Record = { days: (number | null)[]; hours: string; heatmap: string; incidents: Incident[] };
export type HistoryFile = { generated: number; since: number; day0: string; tz: string; nodes: { [pk: string]: Record } };

export const record = lazyFile<HistoryFile>("history.json");
/** Forget the record (a newer report came in, or a test starts over). */
export const resetHistory = record.reset;

const HOUR_STATUS: { [c: string]: string } = { U: "up", Q: "uncertain", L: "likely-down", D: "down", I: "idle", R: "retired" };
const dayTone = (v: number | null) => (v === null || v === undefined ? "none" : v >= 0.99 ? "ok" : v >= 0.5 ? "part" : "bad");
const TONE_BG = { ok: "bg-good", part: "bg-warning", bad: "bg-critical", none: "bg-[var(--ink-3)]" };

function span(seconds: number) {
  if (seconds < 3600) return tr`${fmt(seconds / 60, 0)} min`;
  if (seconds < 2 * 86400) return tr`${fmt(seconds / 3600, 1)} h`;
  return tr`${fmt(seconds / 86400, 1)} days`;
}
// parts of a time in the record's own time zone (Brussels), whatever the reader's
function zoned(t: number, tz: string) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23", weekday: "short" })
    .formatToParts(new Date(t * 1000)).map((x) => [x.type, x.value]));
  return { day: `${parts.year}-${parts.month}-${parts.day}`, hour: Number(parts.hour) };
}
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
          const text = `${dayLabel(iso(i))}: ${v === null ? tr("no record") : pct(v, v > 0.99 && v < 1 ? 1 : 0)}`;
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
const ROW_LABEL = "overflow-hidden whitespace-nowrap text-2xs leading-tight text-ink-2";
// a tick every six hours, as the old grid drew it
const cellClass = (h: number) => cn("h-[11px] bg-surface-2", h % 6 === 0 && h > 0 && "shadow-[-1px_0_0_var(--axis)]");

function Hours({ hours, generated, tz }: { hours: string; generated: number; tz: string }) {
  const last = Math.floor(generated / 3600), first = last - hours.length + 1;
  const rows = new Map<string, string[]>();
  for (let i = 0; i < hours.length; i++) {
    const z = zoned((first + i) * 3600, tz);
    if (!rows.has(z.day)) rows.set(z.day, Array(24).fill("."));
    rows.get(z.day)![z.hour] = hours[i];
  }
  const counts: { [c: string]: number } = {};
  for (const c of hours) counts[c] = (counts[c] || 0) + 1;
  const summary = Object.entries(HOUR_STATUS).filter(([c]) => counts[c]).map(([c, s]) => `${statusOf(s).label}: ${counts[c]} h`).join(", ");
  return (
    <div role="img" aria-label={tr`Hour by hour over 7 days. ${summary || tr("no record")}`} className="grid gap-0.5">
      {[...rows.entries()].slice(-7).map(([day, cells]) => (
        <div key={day} className={ROW}>
          <span className={ROW_LABEL}>{dayLabel(day, { weekday: "short", day: "numeric" })}</span>
          {cells.map((c, h) => <i key={h} className={cellClass(h)} style={HOUR_STATUS[c] ? { background: `var(${statusOf(HOUR_STATUS[c]).color})` } : undefined} />)}
        </div>
      ))}
      <div className={ROW}>{[0, 3, 6, 9, 12, 15, 18, 21].map((h) => <b key={h} className="row-start-1 text-2xs font-normal text-ink-2" style={{ gridColumn: h + 2 }}>{h}</b>)}</div>
    </div>
  );
}

function Heat({ heat }: { heat: string }) {
  const monday = new Date("2026-01-05T12:00:00");
  const name = (k: number) => { const d = new Date(monday); d.setDate(monday.getDate() + k); return d.toLocaleDateString(locale(), { weekday: "short" }); };
  return (
    <div role="img" aria-label={tr("Share of time down by weekday and hour, last 28 days")} className="grid gap-0.5">
      {Array.from({ length: 7 }, (_, k) => (
        <div key={k} className={ROW}>
          <span className={ROW_LABEL}>{name(k)}</span>
          {[...heat.slice(k * 24, k * 24 + 24)].map((c, h) => c === "."
            ? <i key={h} className={cellClass(h)} />
            : <i key={h} className={cn(cellClass(h), "bg-critical")} style={{ opacity: (0.12 + 0.88 * Number(c) / 9).toFixed(2) }} />)}
        </div>
      ))}
      <div className={ROW}>{[0, 6, 12, 18].map((h) => <b key={h} className="row-start-1 text-2xs font-normal text-ink-2" style={{ gridColumn: h + 2 }}>{h} h</b>)}</div>
    </div>
  );
}

// a repeater that drops at night and holds by day: often a solar node whose battery runs out
function nightPattern(heat: string) {
  const mean = (hours: number[]) => {
    const v: number[] = [];
    for (let d = 0; d < 7; d++) for (const h of hours) { const c = heat[d * 24 + h]; if (c !== ".") v.push(Number(c)); }
    return v.length >= 7 ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  const night = mean([0, 1, 2, 3, 4, 5]), day = mean([9, 10, 11, 12, 13, 14, 15, 16]);
  return night !== null && day !== null && night >= 3 && day <= 1;
}

const H4 = "mt-4 mb-2 text-sm font-semibold";

export function History({ pk }: { pk: string }) {
  const { mode } = useRoute();
  const [file, setFile] = useState<HistoryFile | null | undefined | Failed>(undefined);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  useEffect(() => {
    let live = true;
    record.load().then((H) => live && setFile(H));
    return () => { live = false; };
  }, [attempt]);
  if (file === undefined) return <Loading>{tr("Loading the availability record…")}</Loading>;
  if (file === FAILED) return <LoadFailed retry={retry} />;
  const h = file?.nodes?.[pk];
  if (!file || !h) return <p className="text-sm text-ink-2">{file ? tr("No availability record for this repeater yet.") : tr("The availability record is served with the dashboard over http(s).")}</p>;
  const young = (file.generated - file.since) / 3600 < 30 * 24;
  const inc = h.incidents.slice().reverse();
  const item = (i: Incident, k: number) => {
    const len = (i.end ?? file.generated) - i.start, s = statusOf(i.worst);
    return (
      <li key={k} className="flex flex-wrap items-baseline gap-x-2">
        <span className="self-center"><StatusMark status={i.worst} decorative /></span>
        <b>{new Date(i.start * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</b>
        <span className="text-ink-2">{i.end === null ? tr`ongoing for ${span(len)}` : tr`lasted ${span(len)}`} · {s.label}</span>
      </li>
    );
  };
  return (
    <div className="text-sm">
      {young && <Note tone="warning" className="mb-2">{tr`The record started ${dayLabel(zoned(file.since, file.tz).day, { day: "numeric", month: "long" })} (${span(file.generated - file.since)} ago) and fills in over time.`}</Note>}
      {nightPattern(h.heatmap) && <Note tone="warning" className="mb-2">{tr("Outages mostly happen at night. If this repeater runs on solar power, its battery may not last until morning.")}</Note>}
      <h4 className={H4}>{tr("Day by day")}</h4>
      <Days days={h.days} day0={file.day0} />
      <h4 className={H4}>{tr("Hour by hour, last 7 days")}</h4>
      <Hours hours={h.hours} generated={file.generated} tz={file.tz} />
      <h4 className={H4}>{tr("Outages in 30 days")}</h4>
      {!inc.length ? <p className="text-ink-2">{tr("No outage of 30 minutes or more in 30 days.")}</p> : (
        <>
          <ol className="grid gap-1">{inc.slice(0, 5).map(item)}</ol>
          {inc.length > 5 && (
            <details className="mt-2"><summary className="cursor-pointer text-ink-2">{tr`${inc.length - 5} earlier outages`}</summary>
              <ol className="mt-1 grid gap-1">{inc.slice(5).map(item)}</ol></details>
          )}
        </>
      )}
      <details className="mt-4" open={mode === "expert"}>
        <summary className="cursor-pointer font-semibold">{tr("When outages happen (weekday and hour)")}</summary>
        <div className="mt-2"><Heat heat={h.heatmap} /></div>
        <p className="mt-2 text-xs text-ink-2">{tr("Darker: down more often at that time over the last 28 days. Times in Brussels.")}</p>
      </details>
    </div>
  );
}
