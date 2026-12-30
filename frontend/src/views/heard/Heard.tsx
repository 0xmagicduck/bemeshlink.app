// « Am I heard? »: the receptions of one node's adverts from api/v1/heard. The logic is in
// lib/logic/heard.js (run under Node by tests/test_live.py). The chosen node stays in this browser
// and in the address (#heard?node=<key>).
// While listening, the live feed adds the node's adverts as they arrive; without it (a static copy, a
// dropped connection) the endpoint is read again every 15 s, and once a minute with it.
import { useEffect, useRef, useState } from "react";
import { REPORT } from "@/lib/page";
import { advertsOf, heardPick, heardStatus, hopHolder, pathHops } from "@/lib/logic/heard.js";
import { fmt } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { nodeOf, type Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { liveNow, onLivePackets } from "@/app/live";
import { DataTable, type Column } from "@/design/DataTable";
import { Button } from "@/design/ui/button";
import { ViewPage } from "@/design/ViewPage";
import { StatusMark } from "@/design/StatusMark";

type Reception = { feed?: string; id: number; ts: number; observer: string; observer_name?: string; path?: string; snr?: number | null; rssi?: number | null };
type State = "idle" | "loading" | "ready" | "error" | "offline" | "ambiguous" | "unknown" | "empty";

const DAYS = 7;
const LIVE = "https://bemeshlink.app/#heard";
const store = {
  get() { try { return localStorage.getItem("mi-heard"); } catch { return null; } },
  set(pk: string) { try { localStorage.setItem("mi-heard", pk); } catch { /* private mode */ } },
};
const clockTime = (t: number) => new Date(t * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const clockDay = (t: number) => new Date(t * 1000).toLocaleString(locale(), { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
const signal = (value: number | null | undefined, digits: number, unit: string) => Number.isFinite(value) ? fmt(value, digits) + unit : "—";

function Path({ report, path, onNode }: { report: Report; path?: string; onNode(pk: string): void }) {
  const hops = pathHops(path);
  if (!hops.length) return <>{tr("Direct, no repeater")}</>;
  return hops.map((hex, i) => {
    const h = hopHolder(report.nodes, hex) as { pk?: string; name?: string; count?: number };
    return (
      <span key={i}>
        {i > 0 && " → "}
        {h.pk ? (
          <button type="button" title={hex} onClick={() => onNode(h.pk!)} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{h.name}</button>
        ) : (
          <span className="font-key" title={h.count ? tr`${h.count} repeaters share this prefix` : tr("No known repeater holds this prefix")}>{hex}</span>
        )}
      </span>
    );
  });
}

const shownAs = (pk: string) => nodeOf(pk)?.name || pk;

export function Heard({ report = REPORT }: { report?: Report }) {
  const { params, setParams, openNode } = useRoute();
  const [pk, setPk] = useState<string | null>(null);
  const [rows, setRows] = useState<Map<string, Reception>>(() => new Map());
  const [state, setState] = useState<State>("idle");
  const [sent, setSent] = useState(0);
  const [, setTick] = useState(0);
  const current = useRef<string | null>(null);
  const stateNow = useRef(state);
  stateNow.current = state;
  const timer = useRef<ReturnType<typeof setInterval>>(undefined);
  const input = useRef<HTMLInputElement>(null);
  const live = report.nodes.filter((n) => n.status !== "retired");

  async function load(node: string, again = false) {
    if (!again) setState("loading");
    try {
      const response = await fetch(`api/v1/heard?node=${encodeURIComponent(node)}`, { cache: "no-store" });
      if (node !== current.current) return;
      // a static copy (GitHub Pages) has no API, a server without the store no live feed
      if (response.status === 404) { setState("offline"); return; }
      if (!response.ok) throw new Error(String(response.status));
      const items = (await response.json()).data.items as Reception[];
      if (node !== current.current) return;
      setRows((old) => {
        const next = new Map(old);
        for (const p of items) next.set(`${p.feed}:${p.id}`, p);
        return next;
      });
      setState("ready");
    } catch {
      if (node === current.current) setState("error");
    }
  }

  function choose(next: string | false | null) {
    if (next && input.current) input.current.value = shownAs(next);      // the name, whatever was typed or picked
    if (next && next === current.current) return;
    current.current = next || null;
    setPk(next || null);
    setRows(new Map());
    setSent(0);
    clearInterval(timer.current);
    if (!next) { setState(next === false ? "ambiguous" : "unknown"); return; }
    store.set(next);
    setParams({ node: next });
    load(next);
  }
  // its own name stays what it is: two nodes may share it
  const pickTyped = () => { const v = input.current!.value; if (v.trim() && !(current.current && v === shownAs(current.current))) choose(heardPick(report.nodes, v)); };

  // the feed's receptions of the chosen node's adverts join the table as they arrive
  useEffect(() => onLivePackets((batch) => {
    const fresh = current.current ? advertsOf(batch, current.current) as Reception[] : [];
    if (fresh.length) setRows((old) => new Map([...old, ...fresh.map((p) => [`${p.feed || "collector"}:${p.id}`, p] as const)]));
  }), []);

  // a shared #heard?node=<key>, else the node chosen last time in this browser
  useEffect(() => {
    const start = String(params.node || store.get() || "").toLowerCase();
    if (/^[0-9a-f]{8,64}$/.test(start)) choose(heardPick(report.nodes, start));
    return () => clearInterval(timer.current);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function justSent() {
    if (!current.current) pickTyped();
    const node = current.current;
    if (!node) { if (!input.current!.value.trim()) setState("empty"); input.current!.focus(); return; }
    // a little earlier than the press: the advert may already be on its way
    setSent(Date.now() / 1000 - 30);
    let ticks = 0;
    clearInterval(timer.current);
    timer.current = setInterval(() => {
      ticks += 1;
      // with the feed up, once a minute all the same: a phone that left for the radio's app may have missed a round
      if (ticks % (liveNow().status === "online" ? 12 : 3) === 0 && stateNow.current !== "offline") load(node, true);
      else setTick(ticks);
      if (ticks >= 130) clearInterval(timer.current);
    }, 5000);
  }

  const shown = [...rows.values()].sort((a, b) => b.ts - a.ts).slice(0, 200);
  const now = Date.now() / 1000;
  const name = pk ? (nodeOf(pk)?.name || pk.slice(0, 8)) : "";
  const missing = ["empty", "ambiguous", "unknown"].includes(state);
  const status = heardStatus({ state, pk, rows: shown, sent, now }) as { kind: string; observers?: number; receptions?: number };
  const text = ({
    choose: () => tr("Choose your node: type its name, or the first 8 characters or more of its public key."),
    error: () => tr("The receptions could not be loaded. Try again in a moment."),
    ambiguous: () => tr("Several nodes match: pick one from the list."),
    unknown: () => tr("No node matches. Pick one from the list or paste the first 8 characters or more of its public key."),
    loading: () => tr`Loading the receptions of ${name}…`,
    heard: () => tr`${name} is heard. Since you sent it: ${status.observers} observers, ${status.receptions} receptions.`,
    listening: () => tr`Listening for ${name}… Receptions usually show up within five minutes.`,
    silent: () => tr`Nothing heard from ${name} for 10 minutes. Check the radio settings in Join, then send an advert from higher up or outdoors.`,
    history: () => tr`${name} over the last ${DAYS} days: ${status.observers} observers, ${status.receptions} receptions. Send an advert, then press the button.`,
    none: () => tr`No advert from ${name} was heard over the last ${DAYS} days. Send one, then press the button.`,
  } as Record<string, () => string>)[status.kind];

  const columns: Column<Reception>[] = [
    { key: "ts", name: tr("Time"), cell: (p) => (
      <span title={clockDay(p.ts)} className={sent && p.ts >= sent ? "rounded-sm bg-sun px-1 font-semibold text-on-sun" : undefined}>
        {now - p.ts < 86400 ? clockTime(p.ts) : clockDay(p.ts)}
      </span>
    ) },
    { key: "observer", name: tr("Observer"), value: (p) => p.observer_name || p.observer,
      cell: (p) => <span title={p.observer}>{p.observer_name || report.observers.find((o) => o.id === p.observer)?.name || p.observer}</span> },
    { key: "path", name: tr("Path"), cell: (p) => <Path report={report} path={p.path} onNode={openNode} /> },
    { key: "snr", name: tr("SNR"), num: true, cell: (p) => signal(p.snr, 1, " dB") },
    { key: "rssi", name: tr("RSSI"), num: true, cell: (p) => signal(p.rssi, 0, " dBm") },
  ];

  const step = (n: number, title: string, body: React.ReactNode) => (
    <li className="grid grid-cols-[2rem_minmax(0,1fr)] gap-x-2 border-t border-ink pt-4 first:border-t-0 first:pt-0 sm:grid-cols-[3rem_minmax(0,1fr)]">
      <b aria-hidden className="type-place text-2xl leading-none">{n}</b>
      <div className="min-w-0"><h2 className="type-title mb-2 text-lg">{title}</h2>{body}</div>
    </li>
  );
  return (
    <ViewPage title={tr("Am I heard?")} lede={tr("Send an advert from your radio and watch who hears it, through which repeaters and how well.")}>
      <ol className="grid gap-8">
        {step(1, tr("Choose your node"), <>
          <input ref={input} type="search" list="heard-nodes" aria-label={tr("Your node")} autoComplete="off" aria-describedby="heard-hint" aria-invalid={missing}
            placeholder={tr("Name or start of its key")}
            // a node picked in the list writes its key: its name takes the place at once
            onChange={(ev) => { if (live.some((n) => n.pk.slice(0, 16) === ev.target.value)) pickTyped(); }}
            onBlur={pickTyped} onKeyDown={(ev) => { if (ev.key === "Enter") pickTyped(); }}
            className="h-11 w-full max-w-xl rounded border border-ink/80 bg-surface px-3 text-base sm:text-sm" />
          <datalist id="heard-nodes">
            {live.map((n) => <option key={n.pk} value={n.pk.slice(0, 16)}>{n.name}</option>)}
          </datalist>
          <p id="heard-hint" aria-live="polite" className="mt-2 max-w-[70ch] text-sm">{!pk && <>{missing && <StatusMark status="uncertain" decorative />} {text()} </>}<span className="text-xs text-ink-2">{tr("Your choice stays in this browser.")}</span></p>
        </>)}
        {step(2, tr("Send an advert from its app"), <Button variant="solid" size="touch" onClick={justSent}>{tr("I just sent an advert")}</Button>)}
        {step(3, tr("See who hears it"), <>
          <p role="status" aria-live="polite" className="max-w-[70ch] text-sm">
            {status.kind === "offline" ? (
              <>{tr("This check needs the live site, which follows receptions as they arrive. This copy of the dashboard has none.")}{" "}
                <a className="underline" href={LIVE}>{tr("Open it on the live site")}</a></>
            ) : pk && text()}
          </p>
          {shown.length > 0 ? (
            <div className="mt-4"><DataTable label={tr("Receptions of your adverts")} columns={columns} data={shown} rowKey={(p) => `${p.feed}:${p.id}`} sort="ts" /></div>
          ) : status.kind !== "offline" && <p className="mt-2 max-w-[70ch] text-sm text-ink-2">{tr("One line per reception appears here: the time, the observer, the repeaters on the way and the signal.")}</p>}
        </>)}
      </ol>
    </ViewPage>
  );
}
