// Repeater states: shape and colour both carry the state, so it reads without colour vision.
import { tr } from "./i18n";
import type { Status } from "./report";

export type Shape = "circle" | "diamond" | "tri" | "cross" | "ring" | "small";

const STATES: Record<Status, { color: string; shape: Shape }> = {
  up: { color: "--good", shape: "circle" },
  uncertain: { color: "--warning", shape: "diamond" },
  "likely-down": { color: "--serious", shape: "tri" },
  down: { color: "--critical", shape: "cross" },
  idle: { color: "--idle", shape: "ring" },
  retired: { color: "--retired", shape: "small" },
};
// read when drawn, once the page language is set
const LABELS = (): Record<Status, string> => ({
  up: tr("Up"), uncertain: tr("Uncertain"), "likely-down": tr("Likely down"), down: tr("Down"),
  idle: tr("Advert only"), retired: tr("Retired (≥72 h)"),
});

export function statusOf(s: string | undefined) {
  const known = STATES[s as Status];
  return known ? { ...known, label: LABELS()[s as Status] } : { label: s ?? "?", color: "--idle", shape: "circle" as Shape };
}

/** Every state, in the order a key lists them. */
export const STATUSES = Object.keys(STATES) as Status[];
