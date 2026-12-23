// Where the bubble's panel stands: open or not, on the conversation, the form to a person or a request. In memory only.
import { useSyncExternalStore } from "react";
import { store } from "@/lib/store";
import { HAS_ASK, HAS_SUPPORT, MERLE, REPORT, SHELL } from "@/lib/page";
import { language, tr } from "@/lib/i18n";
import { nameOf, placeName } from "@/lib/report";
import { useRoute } from "@/app/route";
import { VIEWS } from "@/app/views";
import type { Context } from "@/views/ask/session";
import { SECRET, current, refresh, type Category } from "@/views/support/threads";
import { notify } from "@/app/notice";

export type Form = { category: Category; message: string; contact: string; transcript: boolean; context: boolean };
export type Panel = {
  open: boolean; screen: "chat" | "form" | "thread"; thread?: string; form: Form | null;
  pinned?: { relay?: string; area?: string }; dropped: boolean;      // what the chip shows beyond the view, and whether it was removed
};

const panel = store<Panel>({ open: false, screen: HAS_ASK ? "chat" : "form", form: null, dropped: false });
export const usePanel = panel.use;
export const patchPanel = (patch: Partial<Panel>) => panel.set({ ...panel.get(), ...patch });
export const openPanel = (patch: Partial<Panel> = {}) => patchPanel({ open: true, ...patch });

export const EMPTY: Form = { category: "help", message: "", contact: "", transcript: true, context: true };
/** The form to a person, with a draft when there is one; what was typed before is never lost to an empty one. */
export const toForm = (draft?: Partial<Form>) => patchPanel({ screen: "form", form: draft ? { ...EMPTY, contact: panel.get().form?.contact ?? "", ...draft } : panel.get().form ?? EMPTY });
export const toThread = (secret: string) => patchPanel({ screen: "thread", thread: secret });
export const toChat = () => patchPanel({ screen: "chat" });

/** `#support=<secret>`, the private link, and `#support`: leave the address bar at once for `back`, then open the panel. */
export function takeLink(back: string) {
  const link = /^#support(?:(?:=|%3D)(.*))?$/i.exec(location.hash);
  if (!link) return;
  history.replaceState(null, "", back);
  if (!HAS_SUPPORT) return;
  const secret = link[1] ?? current();
  if (secret && !SECRET.test(secret)) return notify(tr("This private link is not complete."));
  if (secret) { toThread(secret); refresh(secret, true); } else toForm();
  openPanel();
}

/** What the visitor has on screen and may send with a question; null on the home or once they removed it. */
export function useContextNow(): Context | null {
  const { view, params } = useRoute(), { pinned, dropped } = panel.use();
  if (dropped) return null;
  const relay = pinned?.relay, area = pinned?.area ?? (view === "regions" && Object.hasOwn(REPORT.areas || {}, params.area) ? params.area : undefined);
  return !relay && !area && (view === "overview" || view === "ask") ? null : { view, ...(relay && { relay }), ...(area && { area }) };
}
export const contextLabel = (c: Context) => [c.view === "overview" || c.view === "ask" ? "" : VIEWS[c.view]?.label(),
  c.area && placeName((REPORT.areas?.[c.area] || {}) as Record<string, unknown>), c.relay && nameOf(c.relay)].filter(Boolean).join(" · ");

const query = (q: string) => (cb: () => void) => { const m = window.matchMedia?.(q); m?.addEventListener?.("change", cb); return () => m?.removeEventListener?.("change", cb); };
const SMALL = "(max-width: 639px), (max-height: 499px)";
const onSmall = query(SMALL);
/** A screen the panel fills whole. */
export const useSmall = () => useSyncExternalStore(onSmall, () => !!window.matchMedia?.(SMALL).matches);

const page = (name: string) => (language() === "fr" ? `${name}.html` : `${name}.${language()}.html`);
export const privacyPage = () => page("privacy");
export const nodePage = () => ({ fr: "/noeud", nl: "/mijn-node", en: "/node" })[language()];
export const assistant = () => MERLE || SHELL.brand;
