// The conversation with the assistant: POST api/v1/ask answered as Server-Sent Events. It lives outside React so
// that a view change or a newer report does not lose it, and only in this page's memory: a reload forgets it.
import { useSyncExternalStore } from "react";
import { language } from "@/lib/i18n";

export type Source = { href: string; label: string };
export type Turn = {
  question: string; answer: string; state: "waiting" | "writing" | "done" | "stopped" | "error";
  tools: string[]; sources: Source[]; model?: string; generated?: number; cut?: boolean; code?: string;
};

export const MAX_QUESTION = 500;
const HISTORY = 6;

let turns: Turn[] = [];
let draft = "";      // the question being written; one that got no answer comes back here
let abort: AbortController | null = null;
const listeners = new Set<() => void>();
const change = (next: Turn[]) => { turns = next; for (const fn of listeners) fn(); };

/** Split a stream of Server-Sent Events: the complete ones and what is left of the last. */
export function events(buffer: string): [{ event: string; data: any }[], string] {
  const parts = buffer.split("\n\n"), rest = parts.pop()!;
  return [parts.flatMap((part) => {
    const event = /^event: (.+)$/m.exec(part), data = /^data: (.+)$/m.exec(part);
    return event && data ? [{ event: event[1], data: JSON.parse(data[1]) }] : [];
  }), rest];
}

function apply(turn: Turn, event: string, data: any): Turn {
  if (event === "text") return { ...turn, state: "writing", answer: turn.answer + data.t };
  if (event === "discard") return { ...turn, state: "waiting", answer: "" };
  if (event === "status") return { ...turn, state: "waiting", tools: [...turn.tools, data.tool] };
  if (event === "sources") return { ...turn, sources: data.items };
  if (event === "done") return { ...turn, state: "done", model: data.model, generated: data.generated, cut: data.cut };
  return event === "error" ? { ...turn, state: "error", code: data.code } : turn;
}

export const setDraft = (text: string) => { draft = text; change(turns); };

const RUNNING = (t?: Turn) => t?.state === "waiting" || t?.state === "writing";

export async function send(text: string) {
  const question = text.trim().slice(0, MAX_QUESTION);
  if (!question) return;
  if (RUNNING(turns.at(-1))) return setDraft(question);
  const history = turns.filter((t) => t.state === "done").flatMap((t) => [{ role: "user", text: t.question }, { role: "assistant", text: t.answer }]).slice(-HISTORY);
  const mine = abort = new AbortController();
  let turn: Turn = { question, answer: "", state: "waiting", tools: [], sources: [] };
  const index = turns.length;
  change([...turns, turn]);
  // nothing more once stopped, or once a new conversation has begun
  const set = (next: Turn) => { turn = next; if (abort !== mine) return; if (turn.state === "error") draft ||= question; change([...turns.slice(0, index), turn]); };
  try {
    const response = await fetch("api/v1/ask", { method: "POST", signal: mine.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, lang: language(), history }) });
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

export function stop() {
  const last = turns.at(-1);
  if (!RUNNING(last)) return;
  abort?.abort();
  abort = null;
  change([...turns.slice(0, -1), { ...last!, state: "stopped" }]);
}

export function reset() {
  abort?.abort();
  abort = null;
  draft = "";
  change([]);
}

const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };
export const useTurns = () => useSyncExternalStore(subscribe, () => turns);
export const useDraft = () => useSyncExternalStore(subscribe, () => draft);
export const running = RUNNING;
