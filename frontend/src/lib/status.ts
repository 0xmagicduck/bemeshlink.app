// Repeater states: shape and colour both carry the state, so it reads without colour vision. This is
// the one place that ties a state to its colour token, its shape and its drawing: StatusMark draws the
// paths as SVG, the map engines draw the same ones on their canvases.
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
  idle: tr("Advert only"), retired: tr("No longer heard"),
});

const disc = (r: number) => `M${8 - r} 8a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`;
/** Each shape in a 16 × 16 box. `fill` and `stroke` name an ink: the state's own, or the paper under it;
 *  `halo` is the width of a paper line laid under an open shape, so a cross stays legible on a map. */
export const GLYPHS: Record<Shape, { d: string; fill?: "state" | "paper"; stroke: "state" | "paper"; width: number; halo?: number; round?: boolean }> = {
  circle: { d: disc(5.2), fill: "state", stroke: "paper", width: 1.6 },
  diamond: { d: "M8 2.6 13.4 8 8 13.4 2.6 8Z", fill: "paper", stroke: "state", width: 1.9 },
  tri: { d: "M2 3.6h12L8 13.8Z", fill: "state", stroke: "paper", width: 1.4, round: true },
  cross: { d: "M3.8 3.8l8.4 8.4m0-8.4-8.4 8.4", stroke: "state", width: 2.8, halo: 5 },
  ring: { d: disc(4.4), fill: "paper", stroke: "state", width: 1.6 },
  small: { d: disc(2.6), fill: "state", stroke: "paper", width: 0 },
};

export function statusOf(s: string | undefined) {
  const known = STATES[s as Status];
  return known ? { ...known, label: LABELS()[s as Status] } : { label: s ?? "?", color: "--idle", shape: "circle" as Shape };
}

/** Every state, in the order a key lists them. */
export const STATUSES = Object.keys(STATES) as Status[];
