// The conversation with Merle, the same in the bubble's panel and in the Ask view: the questions stand as titles over
// their answers, then the field, the chip that says what is sent with a question, and the way to support.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { LifeBuoy, X } from "lucide-react";
import { HAS_SUPPORT, REPORT, SHELL, useReport } from "@/lib/page";
import { locale, tr } from "@/lib/i18n";
import { nameOf } from "@/lib/report";
import { statusAt } from "@/lib/relays";
import { useRoute, VIEW_IDS, type ViewId } from "@/app/route";
import { VIEWS } from "@/app/views";
import { usePwa } from "@/app/pwa";
import { cn } from "@/design/cn";
import { Button } from "@/design/ui/button";
import { Note } from "@/design/States";
import { Field } from "@/views/merle/Field";
import { MerleMark } from "@/views/merle/MerleMark";
import { assistant, contextLabel, nodePage, patchPanel, privacyPage, useContextNow, usePanel } from "@/views/merle/panel";
import { categoryName, supportPage } from "@/views/support/threads";
import { MAX_QUESTION, decline, rate, reset, retry, running, send, setDraft, stop, useDraft, useTurns, type Action, type Context, type Source, type Turn } from "./session";
import { Prose, byRef, plain } from "./Prose";

const doing = (tool?: string) => ({
  area_state: tr("I am reading the scores"), incidents: tr("I am looking at the outages"), find_relays: tr("I am looking for the repeaters"),
  relay: tr("I am reading a repeater’s record"), weak_points: tr("I am looking for weak points"), traffic: tr("I am looking at the traffic"),
  hour: tr("I am going back to that hour"), between_areas: tr("I am looking at what the provinces hear"), reach: tr("I am computing the coverage there"), compare: tr("I am comparing with earlier"), search_site: tr("I am searching the whole site"),
  offer_human: tr("I am preparing a message to support"),
  wait: tr("Someone is asking the same thing: I am waiting for that answer"),
} as Record<string, string>)[tool || ""] || tr("I am thinking");

const problem = (code?: string) => ({
  busy: tr`${assistant()} is busy. Try again in a moment.`, rate: tr("Too many questions at once. Wait a minute."),
  daily: tr("You have reached today’s number of questions. Come back tomorrow."),
  budget: tr`${assistant()} has reached its budget for now. The rest of the site works as usual.`,
  paused: tr`${assistant()} is switched off for now. The rest of the site works as usual.`,
  refusal: tr`${assistant()} will not answer this question. Try asking about the network.`,
  too_long: tr("This question is too long."), network: tr("The connection was lost. Try again."),
} as Record<string, string>)[code || ""] || tr`${assistant()} is not available right now. The rest of the site works as usual.`;

/** Merle cannot answer for now, whatever the question: support is then the main way on. */
export const isOff = (t?: Turn) => t?.state === "error" && !["busy", "rate", "refusal", "too_long", "network"].includes(t.code || "");

/** The words of the live region: the step, then that the answer is there; never the text as it comes. */
export const spoken = (t?: Turn) => !t ? "" : running(t) ? doing(t.tools.at(-1)) : t.state === "error" ? problem(t.code)
  : t.state === "stopped" ? tr("Stopped.") : t.rated ? tr("Thank you.") : tr`${assistant()} has answered`;

// what to ask first here and now; `here` needs what is on screen, the others stay without it and share one kept answer
type Suggestion = { text: string; here?: boolean };
function suggestions(view: ViewId, context: Context | null, expert: boolean): Suggestion[] {
  const down = REPORT.summary?.problems?.some((p) => p.severity === "critical" && p.nodes?.some((pk) => /down/.test(statusAt(pk) || "")));
  const outages = { text: tr("Which important repeaters are down?") }, changed = { text: tr("What changed since yesterday?") },
    site = { text: tr("Where would a new repeater help most?") }, stuck = { text: tr("Where does the network get stuck?") }, score = { text: tr("Why is the score not higher?") }, radio = { text: tr("Which radio settings do I need to join?") };
  const now = down ? outages : { text: tr("Is the network working well right now?") };
  const join = [radio, { text: tr("Nobody hears my node: what can I check?") }], cover = [{ text: tr("How is the coverage computed?") }, site];
  const own: Partial<Record<ViewId, Suggestion[]>> = {
    incidents: [{ text: tr("What happened last night?") }, outages, stuck],
    regions: context?.area ? [{ text: tr("How is this area doing?"), here: true }, { text: tr("Do its messages reach the other provinces?"), here: true }, site] : [site], map: cover, planner: cover,
    join, heard: [...join].reverse(), observers: [{ text: tr("How do I become an observer?") }], wardrive: [{ text: tr("How do I take part in wardriving?") }],
  };
  const all = [...(context?.relay ? [{ text: tr("How is this repeater doing?"), here: true }, { text: tr("Who depends on this repeater?"), here: true }] : own[view] || []),
    now, changed, expert ? score : stuck, site, radio];
  return all.filter((s, i) => all.findIndex((o) => o.text === s.text) === i);
}

// the server gives a view's id, or the title of a page of the documentation; a link leads nowhere but this site, its
// public repository, which holds the README and the changelog, and MeshCore's documentation
const PARTS = (): Record<string, string> => ({ reach: tr("Can I connect here?"), fragile: tr("Weak points"), stuck: tr("Where it gets stuck"), between: tr("Between provinces"), replay: tr("Replay that hour") });
const sourceLabel = (s: Source) => PARTS()[s.label] ?? (VIEW_IDS.includes(s.label as ViewId) ? VIEWS[s.label as ViewId].label() : s.label);
const LINK = /^(#[\w=?&-]+|(privacy|api|flash)(\.nl|\.en)?\.html(#[\w-]+)?|\/(noeud|mijn-node|node|idees|ideeen|ideas|canaux|kanalen|channels|support)(\?lang=\w\w)?|https:\/\/github\.com\/0xmagicduck\/bemeshlink\.app\/[^\s?]+|https:\/\/docs\.meshcore\.io\/[\w-]+\/(#[\w-]+)?)$/;

/** What the answer lets one do next. The server names an action and a repeater; the words and the addresses are the page's. */
function Actions({ items, answer }: { items: Action[]; answer: string }) {
  const { navigate, openNode } = useRoute();
  const [pwa, app] = usePwa();
  const several = items.filter((a) => a.do === "relay").length > 1;
  const buttons = (several ? items.filter((a) => a.do !== "relay" || !answer.includes("[[" + a.ref)) : items)      // those are links in the text already
   .slice(0, 3).flatMap((a, i) => {
    if (a.do === "node" || a.do === "privacy") return [<Button key={i} asChild size="sm" className={TAP}><a href={a.do === "node" ? nodePage() : privacyPage()}>{a.do === "node" ? tr("My node page") : tr("Privacy page")}</a></Button>];
    if (a.do === "hour") return Number.isInteger(a.at) ? [<Button key={i} size="sm" className={TAP} onClick={() => navigate("incidents", { at: String(a.at) })}>{tr("Replay that hour")}</Button>] : [];
    const node = "ref" in a && typeof a.ref === "string" ? byRef(a.ref) : undefined;
    if (!node) return [];
    if (a.do === "relay") return [<Button key={i} size="sm" className={cn(TAP, "max-w-full")} onClick={() => openNode(node.pk)}><span className="truncate">{several ? nameOf(node.pk) : tr("Open its sheet")}</span></Button>];
    if (a.do === "map") return [<Button key={i} size="sm" className={TAP} onClick={() => { navigate("map"); openNode(node.pk); }}>{tr("Show on the map")}</Button>];
    if (a.do === "incident") return [<Button key={i} size="sm" className={TAP} onClick={() => navigate("incidents", { repeater: node.pk })}>{tr("See its outage")}</Button>];
    if (a.do !== "watch" || !pwa.supported) return [];
    const on = pwa.watch.includes(node.pk);
    return [<Button key={i} size="sm" aria-pressed={on} className={cn(TAP, "aria-pressed:bg-surface-2")} onClick={() => app.toggleWatch(node.pk)}>{on ? tr("Outage alerts on") : tr("Alert me if it goes down")}</Button>];
  });
  return buttons.length ? <div className="flex flex-wrap gap-2">{buttons}</div> : null;
}

const TAP = "max-lg:h-11";      // a finger's target
const Support = ({ main }: { main?: boolean }) => (
  <Button asChild size="sm" className={TAP} variant={main ? "solid" : "plain"}><a href={supportPage("#new")}><LifeBuoy size={14} aria-hidden />{tr("Write to support")}</a></Button>
);

/** The message Merle proposes to pass on: a draft, that nothing has sent. The support page finds it in this browser (session.ts). */
function Handoff({ turn }: { turn: Turn }) {
  const { category, summary } = turn.handoff!;
  return (
    <section aria-label={tr("Pass this on to support?")} className="rounded border border-ink bg-surface p-3.5">
      <h3 className="type-title flex items-center gap-2 text-sm"><LifeBuoy size={15} aria-hidden />{tr("Pass this on to support?")}</h3>
      <p className="mt-2 border-t border-grid pt-2 text-xs text-ink-2">{categoryName(category)}</p>
      <p className="mt-0.5 text-sm whitespace-pre-line">{summary}</p>
      <p className="mt-2 border-t border-grid pt-2 text-xs text-ink-2">{tr`${assistant()} wrote a draft. Nothing is sent until you have read and confirmed it.`}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button asChild size="sm" className={TAP} variant="solid"><a href={supportPage("#draft")}>{tr("Read before sending")}</a></Button>
        <Button size="sm" className={TAP} variant="quiet" onClick={decline}>{tr("No thanks")}</Button>
      </div>
    </section>
  );
}

function Answer({ turn, last, panel, focus, next }: { turn: Turn; last: boolean; panel: boolean; focus(): void; next(n: number, className: string): ReactNode }) {
  const [said, setSaid] = useState<string | null>(null);
  const busy = running(turn), over = turn.state === "error" || turn.state === "stopped";
  const time = turn.generated ? new Date(turn.generated * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" }) : "";
  const copy = async () => {
    try { await navigator.clipboard.writeText(plain(turn.answer)); setSaid(tr("Copied")); } catch { setSaid(tr("Copying was refused")); }
  };
  const small = cn(TAP, "-ml-2.5 text-ink-2 hover:text-ink aria-pressed:text-ink aria-pressed:underline");
  return (
    <li className={cn("border-t border-ink pt-4 pb-6 first:border-t-0 first:pt-0",
      panel ? "[&:last-child:not(:first-child)]:min-h-[100cqh]" : "scroll-mt-16 [&:last-child:not(:first-child)]:min-h-[70dvh]")}>
      <h2 className={cn("type-title break-words", panel ? "text-base" : "text-lg")}>{turn.question}</h2>
      {turn.context && <p className="mt-0.5 text-xs text-ink-2">{tr`About: ${contextLabel(turn.context)}`}</p>}
      <div className="mt-3 grid grid-cols-[minmax(0,1fr)] gap-3">
        <div aria-busy={busy} className={cn("grid gap-2.5 break-words empty:hidden", panel ? "text-sm leading-relaxed" : "text-base leading-relaxed")}><Prose text={turn.answer} /></div>
        {turn.state === "waiting" && (
          <p className="flex items-center gap-2.5 text-sm text-ink-2"><MerleMark mood="thinking" size={24} />{doing(turn.tools.at(-1))}…</p>
        )}
        {turn.state === "error" && <Note>{problem(turn.code)}{HAS_SUPPORT && isOff(turn) && " " + tr("You can still write to support.")}</Note>}
        {turn.state === "stopped" && <p className="text-sm text-ink-2">{tr("Stopped.")}</p>}
        {turn.cut && <p className="text-sm text-ink-2">{tr("This answer was cut short: ask for one part of it.")}</p>}
        {turn.state === "done" && <Actions items={turn.actions} answer={turn.answer} />}
        {turn.state === "done" && turn.handoff && HAS_SUPPORT && <Handoff turn={turn} />}
        {over && last && (
          <div className="flex flex-wrap gap-2">
            {HAS_SUPPORT && isOff(turn) && <Support main />}
            <Button size="sm" className={TAP} onClick={() => { retry(); focus(); }}>{tr("Try again")}</Button>
          </div>
        )}
        {turn.state === "done" && (
          <div className="border-t border-grid pt-2 text-xs text-ink-2">
            {turn.sources.length > 0 && (
              <ul aria-label={tr("Sources")} className="flex flex-wrap gap-x-3">
                {turn.sources.map((s) => (
                  <li key={s.href + s.label}>{LINK.test(s.href)
                    ? <a href={s.href} className="inline-block py-1 max-lg:py-2.5 text-ink underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{sourceLabel(s)}</a> : sourceLabel(s)}</li>
                ))}
              </ul>
            )}
            <p>{tr`Written by ${turn.model} from the figures of ${time}`}</p>
            <div className="mt-1 flex flex-wrap items-center gap-x-4">
              <Button variant="quiet" size="sm" className={small} onClick={copy}>{said || tr("Copy")}</Button>
              {last && (["good", "bad"] as const).map((v) => (
                <Button key={v} variant="quiet" size="sm" className={small} aria-pressed={turn.rated === v} aria-disabled={!!turn.rated} onClick={() => { if (!turn.rated) rate(v); }}>
                  {v === "good" ? tr("Useful") : tr("Not useful")}</Button>
              ))}
              {last && turn.rated && <span>{tr("Thank you.")}</span>}
              {last && turn.rated === "bad" && HAS_SUPPORT && !turn.handoff && <Support />}
            </div>
          </div>
        )}
        {turn.state === "done" && last && !turn.handoff && next(2, "border-t border-grid")}
      </div>
    </li>
  );
}

export function Conversation({ panel }: { panel: boolean }) {
  useReport();      // the suggestions follow the state of the network
  const { view, mode } = useRoute();
  const turns = useTurns(), draft = useDraft(), context = useContextNow(), pinned = !!usePanel().pinned;
  const field = useRef<HTMLTextAreaElement>(null), list = useRef<HTMLDivElement>(null);
  const last = turns.at(-1), busy = running(last), started = turns.length > 0;
  // a new question comes to the top; the answer then grows without moving the text under the reader
  useEffect(() => {
    const row = list.current?.querySelector<HTMLElement>("ol > li:last-child");
    if (!row) return;
    if (panel) list.current!.scrollTop = row.offsetTop - 16;
    else row.scrollIntoView({ block: "start" });
  }, [turns.length, panel]);
  const focus = () => field.current?.focus({ preventScroll: true });
  const submit = (text: string, about = context) => { if (busy || !text.trim()) return; setDraft(""); send(text, about); focus(); };

  // to begin with, then what one may ask next: never a question already asked
  const offer = (n: number, className: string) => (
    <ul aria-label={tr("For example")} className={className}>
      {suggestions(view, context, mode === "expert").filter((s) => !turns.some((t) => t.question === s.text)).slice(0, n).map((s) => (
        <li key={s.text} className="border-b border-grid">
          <button type="button" onClick={() => submit(s.text, s.here ? context : null)} className={cn("min-h-11 w-full rounded py-2.5 text-left hover:bg-surface-2/60", panel ? "text-sm" : "text-base")}>{s.text}</button>
        </li>
      ))}
    </ul>
  );
  return (
    <>
      <div ref={list} tabIndex={panel ? 0 : undefined} role={panel ? "group" : undefined} aria-label={panel ? tr("Conversation") : undefined}
        className={panel ? "relative min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 outline-offset-[-3px] [container-type:size]" : undefined}>
        {started ? <ol>{turns.map((t, i) => <Answer key={i} turn={t} last={i === turns.length - 1} panel={panel} focus={focus} next={offer} />)}</ol> : (
          <>
            {panel && <p className="mb-5 flex items-start gap-3"><MerleMark size={40} />
              <span className="min-w-0 self-center text-base leading-snug">{tr`Hello, I am ${assistant()}, the AI of ${SHELL.brand}. I read the network’s figures and tell you what they show. What would you like to know?`}</span></p>}
            {offer(panel ? 3 : 5, panel ? "border-t border-ink" : "-mt-6")}
          </>
        )}
      </div>
      <div className={panel ? "border-t border-ink px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]" : "sticky bottom-0 bg-page pt-2 pb-4 max-lg:bottom-[calc(3.5rem+env(safe-area-inset-bottom))] max-lg:pb-3"}>
        {context && (
          <p className="mb-2 flex">
            <span className="inline-flex max-w-full items-center rounded border border-axis bg-surface pl-2.5 text-xs">
              <span className="truncate">{tr`About: ${contextLabel(context)}`}</span>
              <button type="button" aria-label={tr("Do not send what I have on screen")} title={tr("Do not send what I have on screen")} className="grid size-8 max-lg:size-11 shrink-0 place-items-center rounded hover:bg-surface-2"
                onClick={() => { patchPanel(pinned ? { pinned: undefined, dropped: true } : { dropped: true }); focus(); }}><X size={14} aria-hidden /></button>
            </span>
          </p>
        )}
        <Field field={field} label={tr("Your question")} placeholder={started ? tr("Ask something else") : undefined} send={tr("Ask")} value={draft} max={MAX_QUESTION} note="ask-note"
          onChange={setDraft} onSend={() => submit(draft)} onStop={busy && (() => { stop(); focus(); })} />
        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-2 empty:hidden">
          {HAS_SUPPORT && !(last && isOff(last)) && <Support />}
          {started && <Button type="button" variant="quiet" size="sm" className={cn(TAP, "first:-ml-2.5")} onClick={() => { reset(); focus(); }}>{tr("Clear the conversation")}</Button>}
        </div>
        <p id="ask-note" className="mt-2 text-xs text-ink-2">
          {started ? tr`${assistant()} is an AI and can be wrong.` + " " + tr("This conversation stays in this browser for 7 days.")
            : tr`${assistant()} is an AI and can be wrong. Your question is sent to Anthropic, which runs the model: do not write personal data.`}{" "}
          <a href={`${privacyPage()}#assistant`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{tr("Privacy")}</a>
        </p>
      </div>
    </>
  );
}
