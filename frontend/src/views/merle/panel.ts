// Where the bubble's panel stands: open or not, and what its questions are about. In memory only.
import { useSyncExternalStore } from "react";
import { store } from "@/lib/store";
import { HAS_SUPPORT, MERLE, REPORT, SHELL } from "@/lib/page";
import { language } from "@/lib/i18n";
import { nameOf, placeName } from "@/lib/report";
import { useRoute } from "@/app/route";
import { VIEWS } from "@/app/views";
import type { Context } from "@/views/ask/session";
import { supportPage } from "@/views/support/threads";

export type Panel = {
  open: boolean;
  pinned?: { relay?: string; area?: string }; dropped: boolean;      // what the chip shows beyond the view, and whether it was removed
};

const panel = store<Panel>({ open: false, dropped: false });
export const usePanel = panel.use;
export const patchPanel = (patch: Partial<Panel>) => panel.set({ ...panel.get(), ...patch });
export const openPanel = (patch: Partial<Panel> = {}) => patchPanel({ open: true, ...patch });

/** `#support` and `#support=<secret>`: the requests stood in this page until 2.89, and their links and notifications live on. */
export function takeLink() {
  const link = /^#support(?:(?:=|%3D)(.*))?$/i.exec(location.hash);
  if (link && HAS_SUPPORT) location.replace(supportPage(link[1] ? "#support=" + link[1] : ""));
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
