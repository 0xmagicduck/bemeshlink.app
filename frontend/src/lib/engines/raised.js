// What the map in 3D is drawn with, in one script (vite.depth.config.ts): the ground and the repeaters, the living scenery around them,
// and the viewer of one scanned repeater.
export * from "./depth.js";
export { greens, livingLayer } from "./living.js";
export { viewer } from "./scanned.js";
