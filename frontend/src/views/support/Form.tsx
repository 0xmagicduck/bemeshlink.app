// A request to the people who run the site. What will be sent is drawn from the very object that is sent, and nothing
// leaves the page before the visitor confirms (views/support/threads.ts: create).
import { useEffect, useId, useRef, useState } from "react";
import { HAS_ASK } from "@/lib/page";
import { language, tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { Button } from "@/design/ui/button";
import { Note } from "@/design/States";
import { plain } from "@/views/ask/Prose";
import { reset, turnsNow, useTurns, type Context, type Turn } from "@/views/ask/session";
import { EMPTY, assistant, contextLabel, patchPanel, privacyPage, toChat, toThread, useContextNow, usePanel, type Form as Draft } from "@/views/merle/panel";
import { CATEGORIES, categoryName, create, languageName, loadAbout, refusal, useAbout, type Category, type Line, type Request, type Thread } from "./threads";

const MESSAGE = 2000, TURNS = 12;
const cut = (text: string) => [...text].slice(0, MESSAGE).join("");      // whole characters: half an emoji is no text

const lines = (turns: Turn[]): Line[] => turns.filter((t) => t.answer).flatMap((t): Line[] => [{ role: "user", text: cut(t.question) }, { role: "assistant", text: cut(plain(t.answer)) }]).slice(-TURNS);

/** The request exactly as it leaves the page. */
export function request(form: Draft, turns: Turn[], context: Context | null): Request {
  const said = lines(turns), contact = form.contact.trim();
  return { category: form.category, message: form.message.trim(), lang: language(), ...(contact && { contact }),
    ...(form.context && context && { context }), ...(form.transcript && said.length > 0 && { transcript: said }) };
}

/** The parts that go with a message: drawn before it is sent, and in the thread after. */
export function Attached({ of }: { of: Thread["sent"] }) {
  const row = "grid gap-x-3 sm:grid-cols-[7rem_minmax(0,1fr)]";
  return (
    <dl className="grid gap-2 text-sm">
      {of.contact && <div className={row}><dt className="text-xs text-ink-2">{tr("To reach you")}</dt><dd className="[overflow-wrap:anywhere]">{of.contact}</dd></div>}
      {of.context?.view && <div className={row}><dt className="text-xs text-ink-2">{tr("On your screen")}</dt><dd>{contextLabel(of.context) || tr("Home")}</dd></div>}
      {!!of.transcript?.length && (
        <div><dt className="text-xs text-ink-2">{tr`Conversation with ${assistant()}`}</dt>
          <dd tabIndex={0} className="mt-1 max-h-48 overflow-y-auto rounded border border-grid bg-page p-2.5">
            {of.transcript.map((l, i) => <p key={i} className="mt-2 whitespace-pre-line [overflow-wrap:anywhere] first:mt-0"><b className="block text-xs text-ink-2">{l.role === "user" ? tr("You") : assistant()}</b>{l.text}</p>)}
          </dd></div>
      )}
    </dl>
  );
}

const FIELD = "w-full rounded border border-axis bg-surface px-3 py-2.5 text-base aria-[invalid=true]:border-critical";

export function Form({ panel }: { panel: boolean }) {
  const form = usePanel().form ?? EMPTY, turns = useTurns(), context = useContextNow(), about = useAbout();
  const [state, setState] = useState<"" | "sending" | "empty" | (string & {})>("");
  const message = useRef<HTMLTextAreaElement>(null), trap = useRef<HTMLInputElement>(null);
  const id = useId(), set = (patch: Partial<Draft>) => patchPanel({ form: { ...form, ...patch } });
  const body = request(form, turns, context), left = MESSAGE - form.message.length, sending = state === "sending";
  useEffect(() => { loadAbout(); }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (sending) return;
    if (!body.message) { setState("empty"); message.current?.focus(); return; }
    setState("sending");
    const { secret, code } = await create({ ...body, ...(trap.current?.value && { website: trap.current.value }) });
    if (!secret) return setState(code);
    if (body.transcript && turnsNow() === turns) reset();      // it now stands in the request: Merle starts afresh
    patchPanel({ form: null });
    toThread(secret);
  };

  return (
    <form onSubmit={submit} noValidate className={panel ? "min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pt-4 pb-[max(1rem,env(safe-area-inset-bottom))]" : "pb-6"}>
      <h2 tabIndex={-1} data-title className="type-title text-lg outline-none">{tr("Write to a person")}</h2>
      <p className="mt-1 max-w-[60ch] text-sm text-ink-2">{tr("The people who run the site read the requests. The reply comes back here: the site sends no e-mail.")}</p>
      {about?.accepting === false && <Note className="mt-3">{refusal("full")}</Note>}
      <div className="mt-4 grid grid-cols-[minmax(0,1fr)] gap-4">
        <label className="grid gap-1 text-sm font-semibold">{tr("Subject")}
          <select value={form.category} onChange={(e) => set({ category: e.target.value as Category })} className={cn(FIELD, "h-11 py-0 font-normal")}>
            {CATEGORIES.map((c) => <option key={c} value={c}>{categoryName(c)}</option>)}
          </select></label>
        <div className="grid gap-1">
          <label htmlFor={id + "m"} className="text-sm font-semibold">{tr("Your message")}</label>
          <textarea id={id + "m"} ref={message} data-autofocus rows={5} maxLength={MESSAGE} required value={form.message} aria-invalid={state === "empty"} aria-describedby={id + "e"}
            onChange={(e) => { set({ message: e.target.value }); if (state !== "sending") setState(""); }} className={cn(FIELD, "max-h-72 min-h-32 resize-y [field-sizing:content]")} />
          <p id={id + "e"} className="text-xs text-ink-2 empty:hidden">{state === "empty" ? <b className="font-semibold text-critical">{tr("Write your message first.")}</b> : left < 200 ? tr`${left} characters left` : null}</p>
        </div>
        <label className="grid gap-1 text-sm font-semibold">{tr("Another way to reach you (optional)")}
          <input value={form.contact} maxLength={120} autoComplete="off" onChange={(e) => set({ contact: e.target.value })} className={cn(FIELD, "h-11 font-normal")} /></label>
        <input ref={trap} name="website" tabIndex={-1} autoComplete="off" aria-hidden="true" className="hidden" />

        <section aria-labelledby={id + "p"} className="rounded border border-ink bg-surface p-3.5">
          <h3 id={id + "p"} className="type-title text-sm">{tr("What will be sent")}</h3>
          {(context || lines(turns).length > 0) && (
            <div className="mt-2 grid gap-1 border-t border-grid pt-2 text-sm">
              {context && <Check on={form.context} set={(on) => set({ context: on })}>{tr("Include what I have on screen")}</Check>}
              {lines(turns).length > 0 && <Check on={form.transcript} set={(on) => set({ transcript: on })}>{tr`Include the conversation with ${assistant()}`}</Check>}
            </div>
          )}
          <div className="mt-2 border-t border-grid pt-2">
            <p className="text-xs text-ink-2">{categoryName(body.category)} · {languageName()}</p>
            <p className="mt-0.5 mb-2 max-h-48 overflow-y-auto text-sm whitespace-pre-line [overflow-wrap:anywhere]">{body.message || <span className="text-ink-2">{tr("Your message will stand here.")}</span>}</p>
            <Attached of={body} />
          </div>
        </section>

        <p className="text-xs text-ink-2">
          {HAS_ASK && tr("The person who answers may ask an AI for a draft. Your request then goes to Anthropic, without the way to reach you.") + " "}
          {about && tr`A request is deleted ${about.retention_days} days after it is closed.` + " "}
          <a href={`${privacyPage()}#support`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{tr("Privacy")}</a>
        </p>
        <div role="alert" className="empty:hidden">{state && !sending && state !== "empty" && <Note>{refusal(state)}</Note>}</div>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="solid" size="touch" disabled={sending} aria-busy={sending}>{sending ? tr("Sending…") : tr("Send to a person")}</Button>
          {HAS_ASK && <Button type="button" size="touch" variant="quiet" onClick={toChat}>{tr("Cancel")}</Button>}
        </div>
      </div>
    </form>
  );
}

const Check = ({ on, set, children }: { on: boolean; set(on: boolean): void; children: React.ReactNode }) => (
  <label className="flex min-h-9 max-lg:min-h-11 items-center gap-2.5"><input type="checkbox" checked={on} onChange={(e) => set(e.target.checked)} className="size-4.5 shrink-0 accent-ink" />{children}</label>
);
