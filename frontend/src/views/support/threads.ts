// The visitor's requests to support, as the dashboard shows them: which ones this browser holds, and whether an answer
// came. They are written and read on the page /support (meshinsight/web/support.js), which keeps the secrets in
// "mi-support"; here nothing is written, and a secret is only ever sent in a header.
import { language, tr } from "@/lib/i18n";
import { kept, store } from "@/lib/store";

export type Category = "help" | "data" | "privacy" | "account" | "security" | "other";
export type Known = { secret: string; at: number; category: Category; seen: number };      // seen: the last answer read
export type Thread = { state: "waiting" | "answered" | "closed"; title?: string; messages: { id: number; from: "visitor" | "agent" | "human" }[] };

export const categoryName = (c: Category) => ({ help: tr("Using the site or my radio"), data: tr("Wrong data"), privacy: tr("Privacy or legal"),
  account: tr("Volunteer machine, key or access"), security: tr("Security"), other: tr("Something else") })[c] ?? tr("Something else");

/** The support page, in the language of this one. `at`: where it opens (#new, #draft, #request-…). */
export const supportPage = (at = "") => `/support?lang=${language()}${at}`;
export const requestPage = (k: Known) => supportPage("#request-" + Math.round(k.at));      // named without its secret (support.js: hashOf)

function restore(): Known[] {
  const saved = kept("mi-support");
  return saved?.v === 1 && Array.isArray(saved.threads)
    ? saved.threads.filter((t: any) => /^[\w-]{43}$/.test(t?.secret)).map((t: any) => ({ secret: t.secret, at: Number(t.at) || 0, category: t.category, seen: Number(t.seen) || 0 })) : [];
}
const known = store<Known[]>(restore());
/** What the server last said of each; "lost" once it no longer has it. */
const loaded = store<Record<string, Thread | "lost">>({});
export const useKnown = known.use, useLoaded = loaded.use;

/** Read the list again, which the page /support may have changed, then every request: an answer opens a closed one too. */
export async function refreshAll() {
  known.set(restore());
  await Promise.all(known.get().filter((k) => loaded.get()[k.secret] !== "lost").map(async ({ secret }) => {
    try {
      const response = await fetch("api/v1/support/thread", { cache: "no-store", headers: { Authorization: `Bearer ${secret}` } }), data = await response.json();
      if (response.ok || data.code === "unknown") loaded.set({ ...loaded.get(), [secret]: response.ok ? data : "lost" });
    } catch { /* offline: what was last read still stands */ }
  }));
}

export const unread = (k: Known, all: ReturnType<typeof useLoaded>) => {
  const t = all[k.secret];
  return typeof t === "object" && (t.messages.findLast((m) => m.from !== "visitor")?.id ?? 0) > k.seen;
};
