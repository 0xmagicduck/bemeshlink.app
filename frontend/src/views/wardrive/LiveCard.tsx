// "Wardrive from this phone": the card that drives the browser client (live.ts) and reads its state.
import { fmtS } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { WDL } from "@/lib/logic/wardrive-live";
import { Section } from "@/design/ViewPage";
import { Button } from "@/design/ui/button";
import { Note } from "@/design/States";
import { live, useLive } from "./live";

const btn = "max-sm:h-11";

export function LiveCard() {
  useLive();
  const S = live.state;
  const ble = live.available();
  const g = S.gps, wait = live.waitS(), queued = live.loadQueue().length, smart = live.smart(), dfr = S.deferred, L = S.listen;
  const gpsLine = !g ? tr("waiting for a position") : `± ${Math.round(g.acc)} m${g.acc > WDL.maxAccuracyM ? " · " + tr("too imprecise to ping") : ""}`;
  const radioLine = S.self ? `${S.self.name} · ${WDL.channel} ${S.chan && S.chan.added ? tr("(added to the radio)") : ""}` : S.status || tr("not connected");
  const state = L ? tr`Listening for repeaters… Heard: ${L.heard.size}` : !S.auto ? ""
    : wait ? tr`Next ping in ${wait} s at the earliest`
    : smart && dfr && dfr.why === "square" ? tr("Smart ping: you already pinged this 100 m square today. Next ping in a new square.")
    : smart && dfr && dfr.why === "cell" ? tr`Smart ping: the map already holds ${dfr.n} pings here. Next ping where it knows less.`
    : smart ? tr("Next ping in a new 100 m square") : tr("Next ping once you have moved 100 m");
  const time = (ts: number) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const facts: [string, string][] = [
    [tr("Radio"), radioLine],
    [tr("Position"), gpsLine],
    [tr("Pings"), tr`Sent: ${S.sent} · answered: ${S.answered}` + (smart && S.skipped ? " · " + tr`skipped: ${S.skipped}` : "")],
    [tr("Upload"), tr`Received by the server: ${S.uploaded} · waiting: ${queued}`],
  ];

  if (!ble) return (
    <Section title={tr("Wardrive from this phone")}>
      <p className="max-w-[70ch] text-sm">{tr("This browser cannot reach a radio over Bluetooth. Use Chrome or Edge on Android or a computer; on iPhone, the Bluefy browser.")}</p>
    </Section>
  );
  return (
    <Section title={tr("Wardrive from this phone")} className="border border-ink p-4 sm:p-5">
      <p className="max-w-[70ch] text-sm">{tr("No app to install: this page talks to your MeshCore companion radio over Bluetooth and reads your position. As you move it sends a short ping on its own channel and notes which repeaters relay it. The results come straight here, without going through MeshMapper.")}</p>
      <dl className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(min(180px,100%),1fr))] gap-x-4 gap-y-2 border-t border-grid pt-3">
        {facts.map(([k, v]) => (
          <div key={k}><dt className="text-xs text-ink-2">{k}</dt><dd className="font-semibold tabular-nums">{v}</dd></div>
        ))}
      </dl>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {S.device
          ? <Button className={btn} onClick={() => live.run("disconnect")}>{tr("Disconnect")}</Button>
          : <Button variant="solid" className={btn} onClick={() => live.run("connect")}>{tr("Connect the radio")}</Button>}
        {S.chan && (S.auto
          ? <Button variant="solid" className={btn} onClick={() => live.run("stop")}>{tr("Stop")}</Button>
          : <Button variant="solid" className={btn} onClick={() => live.run("start")}>{tr("Start wardriving")}</Button>)}
        {S.chan && <Button className={btn} disabled={S.busy || !!wait || !live.fixOk()} onClick={() => live.run("ping")}>{tr("Ping now")}</Button>}
        {queued > 0 && <Button className={btn} onClick={() => live.run("upload")}>{tr("Send the waiting results")}</Button>}
        <label className="ml-auto inline-flex min-h-11 items-center gap-2 text-sm">
          <input type="checkbox" checked={smart} onChange={(ev) => live.setSmart(ev.target.checked)} className="size-4 accent-[var(--ink)]" />
          {tr("Smart ping")}
        </label>
      </div>
      <p className="mt-3 max-w-[70ch] text-xs text-ink-2">{smart
        ? tr("Smart ping: one automatic ping per 100 m square a day, and none where the map already holds 10 pings. The model counts one ping per square and day anyway; the airtime goes to places it does not know yet. “Ping now” always sends.")
        : tr("Smart ping off: an automatic ping every 100 m, even in places already measured.")}</p>
      {state && <p role="status" className="mt-2 text-sm text-ink-2">{state}</p>}
      {S.error && <Note role="alert" tone="critical" className="mt-2">{S.error}</Note>}
      {S.history.length > 0 && (
        <ol className="mt-3 grid gap-1 text-sm tabular-nums">
          {S.history.map((h) => (
            <li key={h.ts}>{time(h.ts)} · {h.heard.length
              ? h.heard.map(([hop, snr]) => `${hop.toUpperCase()}${snr === null ? "" : ` ${fmtS(snr, 1)} dB`}`).join(", ")
              : tr("no repeater answered")}</li>
          ))}
        </ol>
      )}
      <p className="mt-3 max-w-[70ch] text-xs text-ink-2">{tr("Keep this page open and the screen on: a browser stops reading the radio and the position in the background. The ping does not carry your position over the air; the server only publishes squares of a few hundred metres.")} {tr("Measurements appear on this page the next morning, never the same day, so that nobody can follow a drive as it happens.")}</p>
    </Section>
  );
}
