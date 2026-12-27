import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

// The 3D engine of the map, apart from the page's app: a classic script (a page opened from a file loads no module) that
// sets DEPTH. render.py publishes it in vendor/, lib/engines/atlas.js loads it when the map is raised.
export default defineConfig({
  build: {
    outDir: "../meshinsight/web/app",
    emptyOutDir: false,   // the page is built first, in the same folder
    target: "es2022",
    lib: { entry: fileURLToPath(new URL("./src/lib/engines/raised.js", import.meta.url)), formats: ["iife"], name: "DEPTH", fileName: () => "depth.js" },
  },
});
