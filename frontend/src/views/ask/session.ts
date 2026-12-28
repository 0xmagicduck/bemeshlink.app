// The conversation with Merle: POST api/v1/ask answered as Server-Sent Events. It lives outside React, so the
// bubble's panel and the Ask view draw the same one, and in this browser only, for a week or until it is cleared.
import { language } from "@/lib/i18n";
import { keep, kept, store } from "@/lib/store";
import type { ViewId } from "@/app/route";
import type { Category } from "@/views/support/threads";

export type Source = { href: string; label: string };
export type Context = { view: ViewId; relay?: string; area?: string };
export type Action = { do: "relay" | "map" | "watch"; ref: string } | { do: "incident"; ref: string } | { do: "hour"; at: number } | { do: "node" | "privacy" };
export type Turn = {
  question: string; answer: string; state: "waiting" | "writing" | "done" | "stopped" | "error";
  tools: string[]; sources: Source[]; model?: string; generated?: number; cut?: boolean; code?: string;
  context?: Context; actions: Action[]; handoff?: { category: Category; summary: string }; rated?: "good" | "bad";
};

export const MAX_QUESTION = 500;
const HISTORY = 6, KEY = "mi-merle", TURNS = 20, WEEK = 7 * 86400_000;
const RUNNING = (t?: Turn) => t?.state === "waiting" || t?.state === "writing";
const list = (value: unknown) => (Array.isArray(value) ? value : []);

/** What a reload finds: a turn that was running is stopped, a week-old conversation or an unknown shape is nothing. */
export function restore(now = Date.now()): { turns: Turn[]; hidden: boolean } {
  const saved = kept(KEY);
  if (saved?.v !== 1) return { turns: [], hidden: false };
  const turns = now - saved.at < WEEK ? list(saved.turns).filter((t) => typeof t?.question === "string" && typeof t.answer === "string") : [];
  return { hidden: saved.hidden === true, turns: turns.map((t): Turn => ({ ...t, state: RUNNING(t) ? "stopped" : t.state,
    tools: list(t.tools), sources: list(t.sources), actions: list(t.actions) })) };
}

const first = restore();
const turns = store<Turn[]>(first.turns);
const draft = store("");      // the question being written
/** The visitor put the bubble away (its menu, « Show the chat bubble » brings it back). */
const hidden = store(first.hidden);
let abort: AbortController | null = null;

const save = () => keep(KEY, turns.get().length || hidden.get()
  ? { v: 1, at: Date.now(), turns: turns.get().slice(-TURNS), ...(hidden.get() && { hidden: true }) } : null);

if (!first.turns.length) save();      // too old or unreadable: do not keep it either
// back from /support, which takes the conversation away once it stands in a request
addEventListener("pageshow", (e) => { if (e.persisted) turns.set(restore().turns); });

/** Split a stream of Server-Sent Events: the complete ones and what is left of the last. */
export function events(buffer: string): [{ event: string; data: any }[], string] {
  const parts = buffer.split("\n\n"), rest = parts.pop()!;
  return [parts.flatMap((part) => {
    const event = /^event: (.+)$/m.exec(part), data = /^data: (.+)$/m.exec(part);
    return event && data ? [{ event: event[1], data: JSON.parse(data[1]) }] : [];
  }), rest];
}

function apply(turn: Turn, event: string, data: any): Turn {
  switch (event) {
    case "text": return { ...turn, state: "writing", answer: turn.answer + data.t };
    case "discard": return { ...turn, state: "waiting", answer: "" };
    case "status": return { ...turn, state: "waiting", tools: [...turn.tools, data.tool] };
    case "sources": return { ...turn, sources: data.items };
    case "actions": return { ...turn, actions: data.items };
    case "handoff": return { ...turn, handoff: { category: data.category, summary: data.summary } };
    case "done": return { ...turn, state: "done", model: data.model, generated: data.generated, cut: data.cut };
    case "error": return { ...turn, state: "error", code: data.code };
    default: return turn;
  }
}

export const setDraft = draft.set;

/** Ask. `context` is what the chip showed: what the visitor has on screen, sent only then. */
export async function send(text: string, context?: Context | null) {
  const question = text.trim().slice(0, MAX_QUESTION), before = turns.get();
  if (!question) return;
  if (RUNNING(before.at(-1))) return setDraft(question);
  const history = before.filter((t) => t.state === "done").flatMap((t) => [{ role: "user", text: t.question }, { role: "assistant", text: t.answer }]).slice(-HISTORY);
  const mine = abort = new AbortController();
  let turn: Turn = { question, answer: "", state: "waiting", tools: [], sources: [], actions: [], ...(context && { context }) };
  turns.set([...before, turn]);
  save();      // a reload now finds it, stopped
  // nothing more once stopped, or once a new conversation has begun
  const set = (next: Turn) => {
    turn = next;
    if (abort !== mine) return;
    turns.set([...before, turn]);
    if (!RUNNING(turn)) save();
  };
  try {
    const response = await fetch("api/v1/ask", { method: "POST", signal: mine.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, lang: language(), history, ...(context && { context }) }) });
    if (!response.ok || !response.body) {
      const body = await response.json().catch(() => ({}));
      return set({ ...turn, state: "error", code: body.code || "unavailable" });
    }
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const [found, left] = events(rest + decoder.decode(value, { stream: true }));
      rest = left;
      if (found.length) set(found.reduce((t, e) => apply(t, e.event, e.data), turn));
    }
    if (RUNNING(turn)) set({ ...turn, state: "error", code: "network" });
  } catch {
    if (!mine.signal.aborted) set({ ...turn, state: "error", code: "network" });
  }
}

const last = (patch: Partial<Turn>) => { turns.set([...turns.get().slice(0, -1), { ...turns.get().at(-1)!, ...patch }]); save(); };

export function stop() {
  if (!RUNNING(turns.get().at(-1))) return;
  abort?.abort();
  abort = null;
  last({ state: "stopped" });
}

/** Ask the last question again, in place of the answer that failed or was stopped. */
export function retry() {
  const turn = turns.get().at(-1);
  if (turn?.state !== "error" && turn?.state !== "stopped") return;
  turns.set(turns.get().slice(0, -1));
  send(turn.question, turn.context);
}

/** Forget the conversation, here and in the browser's storage. */
export function reset() {
  abort?.abort();
  abort = null;
  draft.set("");
  turns.set([]);
  save();
}

/** Whether the last answer helped: one more in the server's count of the day, nothing else. */
export function rate(value: "good" | "bad") {
  last({ rated: value });
  fetch("api/v1/ask/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value }) }).catch(() => {});
}
/** « No thanks » to the message Merle proposed to pass on. */
export const decline = () => last({ handoff: undefined });

export const setHidden = (on: boolean) => { hidden.set(on); save(); };
export const useTurns = turns.use, useDraft = draft.use, useHidden = hidden.use;
export const running = RUNNING;
