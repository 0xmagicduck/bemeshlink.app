// Seven days, hour by hour, to read and to scrub. Wide, the days sit side by side in one line; narrow,
// each day is a row of 24 hours, so an hour stays wide enough for a thumb. One slider for the keyboard:
// arrows move an hour, Page Up and Page Down a day, Home and End the ends, Escape lets go. The hour picked
// carries a head, and the hours after it fade: the strip reads as a film stopped there. `line` keeps one low row
// at any width, for a phone's first screen.
import { useMemo, useRef, useState } from "react";
import { locale, tr } from "@/lib/i18n";
import { cn } from "./cn";

export type StripHour = {
  /** Start of the hour, Unix seconds. */
  ts: number;
  /** Height of the bar, 0 to 1 of the strip; null when nothing was observed that hour (hatched). */
  value: number | null;
  /** Ink of the bar; the plain data ink by default. */
  tone?: "data" | "quiet" | "good" | "warning" | "serious" | "critical";
  /** What the hour holds, in words: the readout and the screen reader say it. */
  label: string;
};
type Props = {
  /** The strip's accessible name. */
  label: string;
  hours: StripHour[];
  /** The hour picked, or null (the present). */
  selected?: number | null;
  /** Without it the strip is only read: pointing or stepping shows the readout, nothing is picked. */
  onPick?(ts: number | null): void;
  /** Where the method or the record changed: figures on either side do not compare. */
  breaks?: { ts: number; label: string }[];
  /** Shown while no hour is pointed at or picked. */
  rest?: string;
  /** The usual value, 0 to 1 of the strip: a thin line with its label, when the days stand side by side. */
  usual?: { value: number; label: string };
  /** What the top of the strip stands for; its foot is 0. */
  top?: string;
  /** A stretch to notice, bracketed over the bars: the indexes of its first and last hours, and the hour it opens. */
  run?: { from: number; to: number; ts: number; label: string };
  /** One low row whatever the width, without the readout. */
  line?: boolean;
};

const TONE = { data: "var(--data)", quiet: "var(--rule-2)", good: "var(--good)", warning: "var(--warning)", serious: "var(--serious)", critical: "var(--critical)" };
const dayName = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
const hourName = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function TimeStrip({ label, hours, selected = null, onPick, breaks = [], rest, usual, top, run, line }: Props) {
  const [hover, setHover] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const picked = selected === null ? -1 : hours.findIndex((h) => h.ts === selected);
  const at = hover ?? (picked >= 0 ? picked : null);
  // one group per calendar day in the reader's time zone, each hour in the column of its clock hour
  // shortcut: on the night clocks go back two hours share a column and the later one covers the other
  const days = useMemo(() => {
    const out = new Map<string, { ts: number; cells: { i: number; hour: number }[] }>();
    hours.forEach((h, i) => {
      const d = new Date(h.ts * 1000), key = d.toDateString();
      if (!out.has(key)) out.set(key, { ts: h.ts, cells: [] });
      out.get(key)!.cells.push({ i, hour: d.getHours() });
    });
    return [...out.values()];
  }, [hours]);
  const marks = breaks.filter((b) => b.ts > hours[0]?.ts && b.ts <= hours[hours.length - 1].ts);   // a break outside the strip has no line to explain
  const cut = (i: number) => marks.find((b) => b.ts > (hours[i - 1]?.ts ?? -Infinity) && b.ts <= hours[i].ts && i > 0);
  if (!hours.length) return null;

  const pick = (i: number) => { const k = Math.max(0, Math.min(hours.length - 1, i)); setHover(onPick ? null : k); onPick?.(hours[k].ts); };
  const under = (ev: React.PointerEvent) => {
    const el = document.elementFromPoint(ev.clientX, ev.clientY)?.closest<HTMLElement>("[data-i]");
    return el && box.current?.contains(el) ? Number(el.dataset.i) : null;
  };
  const key = (ev: React.KeyboardEvent) => {
    const from = at ?? hours.length - 1;
    const to = { ArrowLeft: from - 1, ArrowDown: from - 1, ArrowRight: from + 1, ArrowUp: from + 1, PageDown: from - 24, PageUp: from + 24, Home: 0, End: hours.length - 1 }[ev.key];
    if (ev.key === "Escape" && at !== null) { ev.preventDefault(); setHover(null); onPick?.(null); }
    if (to === undefined) return;
    ev.preventDefault();
    pick(at === null && to === from - 1 ? from : to);   // the first step back lands on the latest hour
  };
  const say = (i: number) => `${hourName(hours[i].ts)}: ${hours[i].label}`;
  const now = hours.length - 1;
  // where an hour begins, as a share of the width, once the days stand side by side
  const place = (i: number) => { const d = days.findIndex((x) => x.cells.some((c) => c.i === i)); return (d + days[d].cells.find((c) => c.i === i)!.hour / 24) / days.length; };
  const left = run && place(run.from), right = run && place(run.to) + 1 / 24 / days.length;

  return (
    <div className="@container min-w-0">
      {!line && <p className="mb-2 flex min-h-5 flex-wrap items-baseline gap-x-2 text-sm" aria-hidden>
        {at !== null ? <><b className="tabular-nums">{hourName(hours[at].ts)}</b><span className="text-ink-2">{hours[at].label}</span></>
          : <span className="text-ink-2">{rest ?? tr("Point at an hour to read it.")}</span>}
      </p>}
      <div className={cn("relative", !line && usual && "@2xl:mr-24", !line && top && "@2xl:ml-7", !line && run && "@2xl:pt-6")}>
      {!line && run && onPick && picked < 0 && (
        <button type="button" onClick={() => onPick(run.ts)} style={{ left: `${100 * left!}%`, width: `${100 * (right! - left!)}%` }}
          className="group absolute top-0 hidden h-6 text-xs font-semibold @2xl:block">
          <span aria-hidden className="absolute inset-x-0 bottom-0.5 h-1.5 border-x border-t border-ink" />
          <span className={cn("absolute bottom-2 whitespace-nowrap underline decoration-ink/30 underline-offset-2 group-hover:decoration-ink", left! > 0.5 ? "right-0" : "left-0")}>{run.label}</span>
        </button>
      )}
      {!line && (usual || top) && (
        <div aria-hidden className="pointer-events-none absolute bottom-5 hidden h-14 text-2xs text-ink-2 tabular-nums inset-x-0 @2xl:block">
          {top && <><span className="absolute -top-1 right-full pr-1.5">{top}</span><span className="absolute -bottom-1 right-full pr-1.5">0</span></>}
          {usual && <i className="absolute inset-x-0 z-[2] border-t border-ink" style={{ bottom: `${100 * usual.value}%` }}><span className="absolute left-full -translate-y-1/2 pl-1.5 not-italic whitespace-nowrap">{usual.label}</span></i>}
        </div>
      )}
      <div ref={box} role="slider" tabIndex={0} aria-label={label} aria-valuemin={0} aria-valuemax={now} aria-valuenow={at ?? now} aria-valuetext={say(at ?? now)}
        onKeyDown={key} onBlur={() => setHover(null)} onPointerLeave={(ev) => { if (ev.pointerType !== "touch") setHover(null); }}
        onPointerDown={(ev) => { const i = under(ev); if (i !== null) pick(i); }}
        onPointerMove={(ev) => { const i = under(ev); if (ev.buttons && onPick) { if (i !== null) pick(i); } else setHover(i); }}
        className={cn("grid touch-pan-y select-none", line ? "auto-cols-fr grid-flow-col" : "gap-y-1 @2xl:grid-flow-col @2xl:auto-cols-fr", onPick && "cursor-pointer")}>
        {days.map((day) => (
          <div key={day.ts} className={line ? "flex min-w-0 flex-col-reverse border-l border-[var(--rule-2)]" : "grid grid-cols-[3.25rem_minmax(0,1fr)] items-center @2xl:flex @2xl:flex-col-reverse @2xl:items-stretch @2xl:border-l @2xl:border-[var(--rule-2)]"}>
            <span className={line ? "truncate pl-0.5 text-2xs text-ink-2" : "text-xs text-ink-2 tabular-nums @2xl:truncate @2xl:pt-1 @2xl:pl-1 @2xl:leading-4"}>{line ? new Date(day.ts * 1000).toLocaleDateString(locale(), { weekday: "short" }) : dayName(day.ts)}</span>
            <span className={cn("grid grid-cols-24 border-b border-axis", line ? "h-8 items-end [&>*]:h-6" : "h-7 @2xl:h-14")}>
              {day.cells.map(({ i, hour }) => {
                const h = hours[i], b = cut(i);
                return (
                  <span key={i} data-i={i} style={{ gridColumn: hour + 1, gridRow: 1 }}
                    className={cn("relative flex items-end", !line && "px-[0.5px]", i === at && "z-[1] bg-sun outline outline-1 outline-ink", i === picked && i === at && "outline-2", picked >= 0 && i > picked && i !== at && "opacity-35")}>
                    {i === picked && i === at && <i data-playhead className="absolute -top-1.5 left-1/2 size-2.5 -translate-x-1/2 rounded-[2px] border-2 border-ink bg-sun" />}
                    {b && <i data-break title={b.label} className="absolute inset-y-0 -left-px z-[2] border-l-2 border-dashed border-ink" />}
                    {h.value === null ? <i className="hatch h-full w-full" />
                      : <i className="w-full" style={{ height: h.value > 0 ? `max(2px, ${Math.min(1, h.value) * 100}%)` : 0,
                        background: i === at ? "var(--on-sun)" : TONE[h.tone ?? "data"] }} />}
                  </span>
                );
              })}
            </span>
          </div>
        ))}
      </div>
      </div>
      {!line && (marks.length > 0 || hours.some((h) => h.value === null)) && (
        <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
          {[...new Set(marks.map((b) => b.label))].map((text) => <li key={text} className="flex items-center gap-1.5"><i aria-hidden className="h-3 border-l-2 border-dashed border-ink" />
            <b className="shrink-0 font-semibold">{new Intl.ListFormat(locale()).format(new Set(marks.filter((b) => b.label === text).map((b) => dayName(b.ts))))}</b>{text}</li>)}
          {hours.some((h) => h.value === null) && <li className="flex items-center gap-1.5"><i aria-hidden className="hatch size-3 border border-[var(--rule-2)]" />{tr("Not observed")}</li>}
        </ul>
      )}
    </div>
  );
}
