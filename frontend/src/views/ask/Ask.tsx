// « Ask »: questions about the network, answered by the assistant (meshinsight/assistant) from the figures of
// the current analysis. The questions stand as titles over their answers, like the other reading views.
import { useEffect, useRef, useState } from "react";
import { ArrowUp, Square } from "lucide-react";
import { SHELL } from "@/lib/page";
import { language, locale, tr } from "@/lib/i18n";
import { VIEW_IDS, type ViewId } from "@/app/route";
import { VIEWS } from "@/app/views";
import { Button } from "@/design/ui/button";
import { ViewPage } from "@/design/ViewPage";
import { MAX_QUESTION, reset, running, send, setDraft, stop, useDraft, useTurns, type Source, type Turn } from "./session";
import { Prose, plain } from "./Prose";

const doing = (tool?: string) => ({
  area_state: tr("Reading the scores"), incidents: tr("Reading the outages"), find_relays: tr("Looking for the repeaters"),
  relay: tr("Reading a repeater’s record"), weak_points: tr("Looking for weak points"), traffic: tr("Reading the traffic"),
  reach: tr("Computing the coverage there"), compare: tr("Comparing with earlier"), search_docs: tr("Searching the documentation"),
  wait: tr("Someone is asking the same thing: waiting for that answer"),
} as Record<string, string>)[tool || ""] || tr("Thinking");

const problem = (code?: string) => ({
  busy: tr("The assistant is busy. Try again in a moment."), rate: tr("Too many questions at once. Wait a minute."),
  daily: tr("You have reached today’s number of questions. Come back tomorrow."),
  budget: tr("The assistant has reached its budget for now. The rest of the site works as usual."),
  paused: tr("The assistant is switched off for now. The rest of the site works as usual."),
  refusal: tr("The assistant will not answer this question. Try asking about the network."),
  too_long: tr("This question is too long."), network: tr("The connection was lost. Try again."),
} as Record<string, string>)[code || ""] || tr("The assistant is not available. Try again later.");

const SUGGESTED = () => [tr("Is the network working well right now?"), tr("Which important repeaters are down?"), tr("Why is the score not higher?"),
  tr("Where would a new repeater help most?"), tr("Which radio settings do I need to join?")];

// the server gives a view's id, or the title of a page of the documentation; a link leads nowhere but this site and its
// public repository, which holds the README and the changelog
const sourceLabel = (s: Source) => s.label === "reach" ? tr("Can I connect here?") : VIEW_IDS.includes(s.label as ViewId) ? VIEWS[s.label as ViewId].label() : s.label;
const LINK = /^(#[\w=?&-]+|(privacy|api)(\.nl|\.en)?\.html(#[\w-]+)?|https:\/\/github\.com\/0xmagicduck\/bemeshlink\.app\/[^\s?]+)$/;

function Answer({ turn }: { turn: Turn }) {
  const [said, setSaid] = useState<string | null>(null);
  const busy = running(turn);
  const time = turn.generated ? new Date(turn.generated * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" }) : "";
  const copy = async () => {
    try { await navigator.clipboard.writeText(plain(turn.answer)); setSaid(tr("Copied")); } catch { setSaid(tr("Copying was refused")); }
  };
  return (
    <li className="scroll-mt-16 border-t border-ink pt-4 pb-7 first:border-t-0 first:pt-0 [&:last-child:not(:first-child)]:min-h-[70dvh]">
      <h2 className="type-title text-lg break-words">{turn.question}</h2>
      <div aria-busy={busy} className="mt-3 grid gap-2.5 text-base leading-relaxed break-words">
        <Prose text={turn.answer} />
        {turn.state === "waiting" && (
          <p className="flex items-center gap-2.5 text-sm text-ink-2">
            <span aria-hidden className="h-3 w-[3px] animate-pulse bg-sun" />{doing(turn.tools.at(-1))}…
          </p>
        )}
        {turn.state === "error" && <p className="border-l-2 border-serious pl-3 text-sm">{problem(turn.code)}</p>}
        {turn.state === "stopped" && <p className="text-sm text-ink-2">{tr("Stopped.")}</p>}
        {turn.cut && <p className="text-sm text-ink-2">{tr("This answer was cut short: ask for one part of it.")}</p>}
      </div>
      {turn.state === "done" && (
        <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
          {turn.sources.length > 0 && (
            <ul aria-label={tr("Sources")} className="flex flex-wrap gap-x-3 gap-y-1">
              {turn.sources.map((s) => (
                <li key={s.href + s.label}>{LINK.test(s.href)
                  ? <a href={s.href} className="inline-block py-1 text-ink underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{sourceLabel(s)}</a> : sourceLabel(s)}</li>
              ))}
            </ul>
          )}
          <span>{tr`Written by ${turn.model} from the figures of ${time}`}</span>
          <Button variant="quiet" size="sm" onClick={copy}>{said || tr("Copy")}</Button>
        </div>
      )}
    </li>
  );
}

export function Ask() {
  const turns = useTurns();
  const draft = useDraft();
  const field = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const last = turns.at(-1), busy = running(last);
  // a new question comes into view; the answer then grows without moving the page under the reader
  useEffect(() => { if (turns.length) end.current?.previousElementSibling?.lastElementChild?.scrollIntoView({ block: "start" }); }, [turns.length]);
  const submit = (text: string) => { if (busy || !text.trim()) return; setDraft(""); send(text); field.current?.focus({ preventScroll: true }); };
  const privacy = language() === "fr" ? "privacy.html" : `privacy.${language()}.html`;

  return (
    <ViewPage title={tr("Ask")} lede={tr`Ask about the state of the network, a repeater, your area or how to join. The assistant reads the figures of ${SHELL.brand}.`}
      actions={turns.length > 0 && <Button size="sm" onClick={() => { reset(); field.current?.focus(); }}>{tr("New conversation")}</Button>}>
      <div className="grid max-w-[46rem] gap-6">
        {turns.length > 0 ? <ol>{turns.map((t, i) => <Answer key={i} turn={t} />)}</ol> : (
          <section aria-labelledby="ask-examples">
            <h2 id="ask-examples" className="text-xs font-semibold text-ink-2">{tr("For example")}</h2>
            <ul className="mt-1 border-t border-ink">
              {SUGGESTED().map((q) => (
                <li key={q} className="border-b border-grid">
                  <button type="button" onClick={() => submit(q)} className="min-h-12 w-full rounded py-2.5 text-left text-base hover:bg-surface-2/60">{q}</button>
                </li>
              ))}
            </ul>
          </section>
        )}
        <div ref={end} hidden />
        <p role="status" className="sr-only">{last && (busy ? doing(last.tools.at(-1)) : last.state === "error" ? problem(last.code) : last.state === "stopped" ? tr("Stopped.") : tr("Answer ready"))}</p>
        <form onSubmit={(e) => { e.preventDefault(); submit(draft); }} className="sticky bottom-0 bg-page pt-2 pb-4 max-lg:pb-20 max-lg:expert:pb-4">
          <div className="flex items-end gap-2 rounded border border-ink bg-surface p-1.5 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-ink">
            <textarea ref={field} value={draft} onChange={(e) => setDraft(e.target.value)} rows={1} maxLength={MAX_QUESTION} aria-label={tr("Your question")}
              aria-describedby="ask-note" placeholder={turns.length ? tr("Ask something else") : tr("Your question")} enterKeyHint="send"
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(draft); } }}
              className="max-h-40 min-h-11 flex-1 resize-none bg-transparent px-2.5 py-2.5 text-base outline-none [field-sizing:content] placeholder:text-ink-2" />
            {busy ? <Button type="button" size="touch" onClick={() => { stop(); field.current?.focus({ preventScroll: true }); }}><Square size={14} aria-hidden />{tr("Stop")}</Button>
              : <Button type="submit" variant="solid" size="touch" disabled={!draft.trim()}><ArrowUp size={16} aria-hidden />{tr("Ask")}</Button>}
          </div>
          <p id="ask-note" className="mt-2 text-xs text-ink-2">
            {tr("Answers can be wrong. Your question is sent to Anthropic, which runs the model: do not write personal data.")}{" "}
            <a href={`${privacy}#assistant`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{tr("Privacy")}</a>
          </p>
        </form>
      </div>
    </ViewPage>
  );
}
