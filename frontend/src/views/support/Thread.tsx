// One request and its answers. A person sends the replies, and each one says so, and whether an AI prepared it; Merle has no voice here.
import { useEffect, useRef, useState } from "react";
import { UserRound } from "lucide-react";
import { HAS_ASK } from "@/lib/page";
import { duration } from "@/lib/format";
import { locale, tr } from "@/lib/i18n";
import { SHELL } from "@/lib/page";
import { usePwa } from "@/app/pwa";
import { cn } from "@/design/cn";
import { Button } from "@/design/ui/button";
import { Empty, Loading, Note } from "@/design/States";
import { Field } from "@/views/merle/Field";
import { assistant, toChat, toForm } from "@/views/merle/panel";
import { Attached } from "./Form";
import { act, categoryName, erase, loadAbout, markSeen, privateLink, refresh, refusal, useAbout, useLoaded, type Message, type Thread as Data } from "./threads";

const MESSAGE = 2000;
const when = (ts: number) => new Date(ts * 1000).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" });
const day = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { dateStyle: "long" });

/** To Merle where it answers, else to a new request. */
const Back = () => (
  <Button size="sm" variant="quiet" className="-ml-2.5 max-lg:h-11" onClick={() => (HAS_ASK ? toChat() : toForm())}>{HAS_ASK ? tr`Back to ${assistant()}` : tr("New request")}</Button>
);

function Said({ m }: { m: Message }) {
  const human = m.from === "human";
  return (
    <li className={cn("border-t border-grid py-3 first:border-ink", human && "rounded border border-ink bg-surface px-3.5 first:border-ink [&+li]:border-t-0")}>
      <p className="flex flex-wrap items-center gap-x-2 text-xs text-ink-2">
        {human ? <b className="flex items-center gap-1.5 text-ink"><span className="grid size-5 shrink-0 place-items-center rounded-full bg-sun text-on-sun"><UserRound size={13} aria-hidden /></span>{m.ai ? tr("Prepared with AI, read and sent by a person") : tr("Written by a person")} · {SHELL.brand}</b> : <b>{tr("You")}</b>}
        <time dateTime={new Date(m.at * 1000).toISOString()}>{when(m.at)}</time>
      </p>
      <p className="mt-1.5 text-sm leading-relaxed whitespace-pre-line [overflow-wrap:anywhere]">{m.text}</p>
    </li>
  );
}

function Open({ secret, t }: { secret: string; t: Data }) {
  const about = useAbout();
  const [pwa, app] = usePwa();
  const [text, setText] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState(""), [said, setSaid] = useState(""), [sure, setSure] = useState(false);
  const end = useRef<HTMLLIElement>(null), count = useRef(0);
  const closed = t.state === "closed", { contact, context, transcript } = t.sent || {};
  useEffect(() => { if (t.state === "waiting") loadAbout(); }, [t.state]);
  // the thread opens on its latest message, and a new one comes into view
  useEffect(() => {
    if (t.messages.length > 1 && t.messages.length > count.current) end.current?.scrollIntoView({ block: "nearest" });
    count.current = t.messages.length;
  }, [t.messages.length]);
  const run = async (work: () => Promise<string>) => {
    setBusy(true); setError(""); setSaid("");
    const code = await work();
    setBusy(false); setError(code);
    return !code;
  };
  const write = async () => { if (text.trim() && !busy && await run(() => act(secret, "", { text: text.trim() }))) setText(""); };
  const copy = async () => {
    try { await navigator.clipboard.writeText(privateLink(secret)); setSaid(tr("Copied") + ". " + tr("Whoever has this link can read and answer this request.")); }
    catch { setSaid(tr("Copying was refused")); }
  };
  const notifyMe = async () => {
    if (t.notify) return run(() => act(secret, "/push", { off: true }));
    const sub = await app.pushSubscription();
    if (!sub) return setSaid(tr("Notifications are not available here, or were refused."));
    return run(() => act(secret, "/push", { endpoint: sub.endpoint, keys: sub.keys }));
  };
  return (
    <>
      <h2 tabIndex={-1} data-title className="type-title text-lg outline-none">{categoryName(t.category)}</h2>
      <p className="mt-1 text-sm text-ink-2">
        {t.state === "waiting" ? <>{t.messages.some((m) => m.from === "human") ? tr("Your last message has no answer yet.") : tr`Sent on ${when(t.created)}. Nobody has answered yet.`}{" "}
          {about?.typical_h ? tr`A first reply usually takes about ${duration(about.typical_h < 1 ? about.typical_h * 3600 : Math.round(about.typical_h) * 3600)}.` : tr("No delay is promised.")}</>
          : t.state === "answered" ? HAS_ASK ? tr`A person is handling this request. ${assistant()} does not answer here.` : tr("A person has answered.")
            : <>{t.closed_by === "visitor" ? tr("You closed this request.") : t.closed_by === "human" ? tr("The person who answered closed this request.") : tr("Closed after a long silence.")}{" "}
              {t.expires && tr`It will be deleted on ${day(t.expires)}.`}</>}
      </p>
      <ol aria-label={tr("Messages")} className="mt-4">{t.messages.map((m) => <Said key={m.id} m={m} />)}<li ref={end} aria-hidden className="scroll-mb-4" /></ol>
      {(contact || context?.view || !!transcript?.length) && (
        <details className="border-t border-grid py-2.5 text-sm"><summary className="cursor-pointer max-lg:py-3.5 text-xs font-semibold text-ink-2">{tr("What was sent with it")}</summary>
          <div className="mt-2"><Attached of={t.sent} /></div></details>
      )}
      {!closed && (
        <div className="mt-3"><Field label={tr("Add a message")} send={tr("Send to a person")} value={text} max={MESSAGE} onChange={setText} onSend={write} busy={busy} /></div>
      )}
      <div role="alert" className="mt-3 empty:hidden">{error && <Note>{refusal(error)}</Note>}</div>
      <p role="status" className="mt-3 text-xs text-ink-2 empty:hidden">{said}</p>
      <div className="mt-4 flex flex-wrap gap-2 border-t border-grid pt-3">
        {closed && <Button size="sm" className="max-lg:h-11" onClick={() => toForm()}>{tr("New request")}</Button>}
        {!closed && pwa.push && <Button size="sm" aria-pressed={t.notify} className="aria-pressed:bg-surface-2 max-lg:h-11" disabled={busy} onClick={notifyMe}>{t.notify ? tr("Notifications on") : tr("Notify me")}</Button>}
        <Button size="sm" className="max-lg:h-11" onClick={copy}>{tr("Copy the private link")}</Button>
        {!closed && <Button size="sm" className="max-lg:h-11" disabled={busy} onClick={() => run(() => act(secret, "/close", {}))}>{tr("Close the request")}</Button>}
        {!sure && <Button size="sm" className="max-lg:h-11" onClick={() => setSure(true)}>{tr("Delete")}</Button>}
      </div>
      {sure && (
        <div role="group" aria-label={tr("Delete")} className="mt-3 rounded border border-ink bg-surface p-3 text-sm">
          <p>{tr("The request and its answers will be erased for you and for the site. This cannot be undone.")}</p>
          <div className="mt-2.5 flex flex-wrap gap-2">
            <Button size="sm" className="max-lg:h-11" variant="solid" autoFocus disabled={busy} onClick={async () => { if (await run(() => erase(secret))) (HAS_ASK ? toChat : toForm)(); }}>{tr("Delete the request")}</Button>
            <Button size="sm" className="max-lg:h-11" variant="quiet" onClick={() => setSure(false)}>{tr("Keep it")}</Button>
          </div>
        </div>
      )}
    </>
  );
}

export function Thread({ secret, panel }: { secret: string; panel: boolean }) {
  const t = useLoaded()[secret];
  useEffect(() => { refresh(secret, true); }, [secret]);
  useEffect(() => { if (typeof t === "object") markSeen(secret); }, [secret, t]);
  return (
    <div className={panel ? "min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))]" : "pb-6"}>
      <Back />
      <div className="mt-1.5">
        {typeof t === "object" ? <Open key={secret} secret={secret} t={t} />
          : t === "lost" ? <Empty title={tr("This request no longer exists.")} action={<Button size="sm" className="max-lg:h-11" onClick={() => toForm()}>{tr("New request")}</Button>}>{tr("It was deleted, by you, by the site or because its time was over.")}</Empty>
            : t === "failed" ? <Empty title={tr("The request could not be read.")} action={<Button size="sm" className="max-lg:h-11" onClick={() => refresh(secret, true)}>{tr("Try again")}</Button>} />
              : <Loading rows={3}>{tr("Loading the request…")}</Loading>}
      </div>
    </div>
  );
}
