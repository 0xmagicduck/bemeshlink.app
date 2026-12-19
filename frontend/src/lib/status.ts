// Repeater states: shape and colour both carry the state, so it reads without colour vision.
import { tr } from "./i18n";
import type { Status } from "./report";

export type Shape = "circle" | "diamond" | "tri" | "cross" | "ring" | "small";

const STATES: Record<Status, { label: string; color: string; shape: Shape }> = {
  up: { label: "Up", color: "--good", shape: "circle" },
  uncertain: { label: "Uncertain", color: "--warning", shape: "diamond" },
  "likely-down": { label: "Likely down", color: "--serious", shape: "tri" },
  down: { label: "Down", color: "--critical", shape: "cross" },
  idle: { label: "Advert only", color: "--idle", shape: "ring" },
  retired: { label: "Retired (≥72 h)", color: "--retired", shape: "small" },
};

export function statusOf(s: string | undefined) {
  const known = STATES[s as Status];
  return known ? { ...known, label: tr(known.label) } : { label: s ?? "?", color: "--idle", shape: "circle" as Shape };
}

/** Every state, in the order a key lists them. */
export const STATUSES = Object.keys(STATES) as Status[];
