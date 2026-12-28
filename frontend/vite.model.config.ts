import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

// The 3D viewer of a scanned repeater, for the pages that show one alone: a classic script that sets MODEL, put in the page.
export default defineConfig({
  publicDir: false,
  build: {
    outDir: "../meshinsight/web",
    emptyOutDir: false,
    target: "es2022",
    lib: { entry: fileURLToPath(new URL("./src/pages/model.js", import.meta.url)), formats: ["iife"], name: "MODEL", fileName: () => "model.js" },
  },
});
