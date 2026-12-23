// The visitor's requests to the people who run the site (meshinsight/support.py, api/v1/support). There is no account:
// this browser draws a secret for each request, sends it in a header and never in an address, and keeps it.
import { language, tr } from "@/lib/i18n";
import { keep, kept, store } from "@/lib/store";
import { notify } from "@/app/notice";
import type { Context } from "@/views/ask/session";

export const CATEGORIES = ["help", "data", "privacy", "account", "security", "other"] as const;
export type Category = (typeof CATEGORIES)[number];
export type Known = { secret: string; at: number; category: Category; seen: number };      // seen: the last human message read
export type Line = { role: "user" | "assistant"; text: string };
export type Request = { category: Category; message: string; lang: string; contact?: string; context?: Context; transcript?: Line[]; website?: string };
export type Message = { id: number; from: "visitor" | "human"; at: number; text: string; ai?: boolean };      // ai: the person started from an AI draft
export type Thread = {
  state: "waiting" | "answered" | "closed"; category: Category; lang: string; created: number; updated: number;
  closed_by: "visitor" | "human" | "time" | null; expires: number | null; notify: boolean;
  sent: { contact?: string; context?: Context | null; transcript?: Line[] }; messages: Message[];
};
export type About = { typical_h: number | null; retention_days: number; accepting: boolean };

const KEY = "mi-support", ROOT = "api/v1/support", KEPT = 5;
export const SECRET = /^[\w-]{43}$/;

export const categoryName = (c: Category) => ({ help: tr("Using the site or my radio"), data: tr("Wrong data"), privacy: tr("Privacy or legal"),
  account: tr("Volunteer machine, key or access"), security: tr("Security"), other: tr("Something else") })[c] ?? tr("Something else");

export const refusal = (code?: string) => ({
  blocked: tr("Messages from this connection are no longer accepted. The privacy page gives an address."),
  too_many: tr("You already have several open requests. Close one or wait for a reply."),
  full: tr("Too many requests are waiting. Try again tomorrow."),
  rate: tr("Too many attempts at once. Wait a minute."), too_long: tr("This message is too long."),
  closed: tr("This request is closed: it takes no more messages."), network: tr("The connection was lost. Try again."),
} as Record<string, string>)[code || ""] || tr("The message could not be sent. Try again later.");

function restore(): Known[] {
  const saved = kept(KEY);
  return saved?.v === 1 && Array.isArray(saved.threads)
    ? saved.threads.filter((t: any) => SECRET.test(t?.secret)).map((t: any) => ({ secret: t.secret, at: Number(t.at) || 0, category: t.category, seen: Number(t.seen) || 0 })) : [];
}
const known = store<Known[]>(restore());
/** What the server last said of each: a thread, or why there is none. */
const loaded = store<Record<string, Thread | "lost" | "failed">>({});
const about = store<About | null>(null);
export const useKnown = known.use, useLoaded = loaded.use, useAbout = about.use;

const save = (next: Known[]) => { known.set(next.slice(0, KEPT)); keep(KEY, known.get().length ? { v: 1, threads: known.get() } : null); };
const remember = (secret: string, t: Thread) => {
  loaded.set({ ...loaded.get(), [secret]: t });
  if (!known.get().some((k) => k.secret === secret)) save([{ secret, at: t.created, category: t.category, seen: 0 }, ...known.get()]);
};

type Reply = { code: string; data?: any };
async function call(path: string, secret?: string, method = "GET", body?: unknown): Promise<Reply> {
  try {
    const response = await fetch(ROOT + path, { method, cache: "no-store", headers: {
      ...(secret && { Authorization: `Bearer ${secret}` }), ...(method !== "GET" && { "Content-Type": "application/json" }) },
      ...(body !== undefined && { body: JSON.stringify(body) }) });
    const data = await response.json().catch(() => ({}));
    return response.ok ? { code: "", data } : { code: data.code || "unavailable" };
  } catch { return { code: "network" }; }
}

/** 32 random bytes, base64url: only this browser and the private link hold it. */
const draw = () => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=/g, "");
let tried = { body: "", secret: "" };      // the same request sent again after a lost answer is the same thread

/** Send a confirmed request; the thread's secret, or the server's refusal. */
export async function create(request: Request): Promise<{ secret?: string; code: string }> {
  const body = JSON.stringify(request);
  if (tried.body !== body) tried = { body, secret: draw() };
  const { secret } = tried;
  let { code, data } = await call("", undefined, "POST", { secret, ...request });
  if (code === "network" || code === "unavailable") {      // only the answer may be lost: a request that arrived must stay in its writer's hands
    const arrived = await call("/thread", secret);
    if (!arrived.code) ({ code, data } = arrived);
  }
  if (code) return { code };
  tried = { body: "", secret: "" };
  remember(secret, data);
  return { code, secret };
}

const forget = (secret: string) => save(known.get().filter((k) => k.secret !== secret));

/** Read a thread again. One the server no longer has is forgotten, and said (`quiet` when its own screen says it). */
export async function refresh(secret: string, quiet = false) {
  const { code, data } = await call("/thread", secret);
  if (!code) return remember(secret, data);
  if (code === "unknown") {
    if (!quiet && known.get().some((k) => k.secret === secret)) notify(tr("One of your requests was deleted."));
    forget(secret);
    loaded.set({ ...loaded.get(), [secret]: "lost" });
  } else if (typeof loaded.get()[secret] !== "object") loaded.set({ ...loaded.get(), [secret]: "failed" });
}

/** Write, close, or ask for notifications: "" once done, else the refusal's code. */
export async function act(secret: string, path: "" | "/close" | "/push", body: object) {
  const { code, data } = await call("/thread" + path, secret, "POST", body);
  if (!code) remember(secret, data);
  else if (code === "unknown") refresh(secret, true);
  return code;
}
export async function erase(secret: string) {
  const { code } = await call("/thread", secret, "DELETE", {});
  if (code && code !== "unknown") return code;
  forget(secret);
  return "";
}

export const loadAbout = () => call("").then(({ code, data }) => { if (!code) about.set(data); });

const lastHuman = (t: Thread | "lost" | "failed" | undefined) => (typeof t === "object" ? t.messages.findLast((m) => m.from === "human")?.id ?? 0 : 0);
export const unread = (k: Known, all: ReturnType<typeof useLoaded>) => lastHuman(all[k.secret]) > k.seen;
export function markSeen(secret: string) {
  const id = lastHuman(loaded.get()[secret]);
  if (known.get().some((k) => k.secret === secret && k.seen < id)) save(known.get().map((k) => (k.secret === secret ? { ...k, seen: id } : k)));
}

/** The request « My request » opens: one with an unread reply, else the newest one not known to be closed. */
export const current = () => (known.get().find((k) => unread(k, loaded.get()))
  ?? known.get().find((k) => { const t = loaded.get()[k.secret]; return typeof t !== "object" || t.state !== "closed"; }))?.secret;
/** Read every thread again: a person's reply opens a closed one too. */
export const refreshAll = () => { for (const k of known.get()) refresh(k.secret); };

export const privateLink = (secret: string) => `${location.origin}${location.pathname}#support=${secret}`;
export const languageName = () => new Intl.DisplayNames([language()], { type: "language" }).of(language());
