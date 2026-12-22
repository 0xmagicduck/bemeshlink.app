// The hour the map shows: null is now. Picked in the strip, played hour by hour, kept in the address (?at=) once the
// reader rests on it. The states come from history.json, fetched the first time an hour is asked for.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FAILED, type Failed } from "@/lib/lazy";
import { nodeOf, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { useAtlas } from "@/views/map/Atlas";
import { useCalm } from "@/design/motion";
import { record, type HistoryFile } from "@/views/node/History";
import { followed } from "@/lib/outages";
import type { Repeater } from "@/lib/relays";

const HOUR = 3600;
export type Past = { codes: Record<string, string>; /** The followed repeaters out at that hour, the latest to go silent first. */ out: { pk: string; since: number }[] };

/** Every repeater as it was at an hour: its letter, lower case once its silence is over a day old (AtlasHandle.at). */
export function stateAt(file: HistoryFile, at: number): Past {
  const codes: Past["codes"] = {}, out: Past["out"] = [];
  for (const [pk, r] of Object.entries(file.nodes)) {
    const code = r.hours[at / HOUR - (Math.floor(file.generated / HOUR) - r.hours.length + 1)];
    if (!code || code === ".") continue;
    codes[pk] = code;
    if (code !== "L" && code !== "D") continue;
    const i = r.incidents.find((x) => (x.last ?? x.start) < at + HOUR && (x.end === null || x.end > at));
    const since = i ? i.last ?? i.start : null;
    if (since !== null && since < at - 86400) codes[pk] = code.toLowerCase();
    if (since !== null && followed(nodeOf(pk) as Repeater | undefined)) out.push({ pk, since });
  }
  return { codes, out: out.sort((a, b) => b.since - a.since) };
}

export function useReplay(report: Report) {
  const { params, setParams } = useRoute();
  const week = report.hours, atlas = useAtlas(), calm = useCalm();
  const first = week?.t0 ?? 0, last = first + ((week?.out.length ?? 0) - 2) * HOUR;   // the hour under way is the present
  const [at, setAt] = useState<number | null>(() => Number(params.at) || null);
  const [playing, setPlaying] = useState(false);
  const [file, setFile] = useState<HistoryFile | null | undefined | Failed>(undefined);
  const [attempt, setAttempt] = useState(0);
  const write = useRef(setParams);
  write.current = setParams;
  const hour = at !== null && week && at >= first && at <= last ? at - (at % HOUR) : null;

  useEffect(() => { setAt(Number(params.at) || null); setPlaying(false); }, [params.at]);   // a link, or Back
  useEffect(() => {   // not at every step: browsers refuse a page that rewrites its address too often
    if (playing || String(at ?? "") === (params.at ?? "")) return;
    const timer = setTimeout(() => write.current({ at }), 400);
    return () => clearTimeout(timer);
  }, [at, playing]);
  const wanted = hour !== null;
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    record.load().then((f) => { if (live) setFile(f); });
    return () => { live = false; };
  }, [wanted, attempt, report.meta.generated]);
  const past = useMemo(() => (hour !== null && file && file !== FAILED ? stateAt(file, hour) : null), [hour, file]);
  useEffect(() => { atlas?.atlas()?.at(past?.codes ?? null); }, [past]);
  useEffect(() => {
    if (!playing || !file || file === FAILED) return;
    const timer = setInterval(() => setAt((t) => (t === null ? t : Math.min(last, t + HOUR))), calm ? 1200 : 400);
    return () => clearInterval(timer);
  }, [playing, file, last, calm]);
  useEffect(() => { if (playing && at !== null && at >= last) setPlaying(false); }, [at, playing, last]);

  return {
    at: hour, past, file, playing,
    /** The hour a link asked for, when it is too old to be kept. */
    gone: at !== null && week && at < first ? at : null,
    pick: useCallback((ts: number | null) => { setAt(ts); if (ts === null) setPlaying(false); }, []),
    step: (by: number) => { setPlaying(false); setAt(Math.min(last, Math.max(first, (hour ?? last) + by * HOUR))); },
    toggle: () => { if (!playing && (hour === null || hour >= last)) setAt(first); setPlaying(!playing); },
    retry: useCallback(() => setAttempt((n) => n + 1), []),
    atEnd: hour === null || hour >= last,
  };
}
export type Replay = ReturnType<typeof useReplay>;
