// The installable app and its alerts, wired to the page: the logic is lib/logic/pwa.js (plain JS,
// run under Node by tests/test_watch.py); this file gives it the page's words and repeaters once.
import { useSyncExternalStore } from "react";
import { createPwa } from "@/lib/logic/pwa.js";
import { language, tr } from "@/lib/i18n";
import { nameOf, nodeOf } from "@/lib/report";
import { isDeclared, relayStory, stateOf, statusAt, type Repeater } from "@/lib/relays";
import { SHELL } from "@/lib/page";
import { notify } from "./notice";

type Pwa = ReturnType<typeof createPwa>;
let pwa: Pwa | null = null;

/** The app's handle, created at the first use (it registers the service worker). */
export function startPwa(): Pwa {
  return pwa ??= createPwa({
    tr, notice: notify, nameOf, nodes: () => ({ get: nodeOf }), relayStory: (n: Repeater) => (isDeclared(n) ? stateOf(n).label + " · " : "") + relayStory(n),
    isOut: (pk: string) => ["down", "likely-down"].includes(statusAt(pk) ?? ""), brand: SHELL.brand, lang: language(),
  });
}

/** Forget the handle (tests start over with another browser). */
export const resetPwa = () => { pwa = null; };

export function usePwa() {
  const handle = startPwa();
  return [useSyncExternalStore(handle.subscribe, handle.get), handle] as const;
}
