import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

// The 3D office of the support page: a classic script that sets OFFICE. render.py publishes it in vendor/, support.js loads
// it when the page can show it. three.js is MIT and asks for its notice, which the build would drop.
export default defineConfig({
  publicDir: false,
  build: {
    outDir: "../meshinsight/web/app",
    emptyOutDir: false,   // the page is built first, in the same folder
    target: "es2022",
    lib: { entry: fileURLToPath(new URL("./src/pages/office.js", import.meta.url)), formats: ["iife"], name: "OFFICE", fileName: () => "office.js" },
    rolldownOptions: { output: { postBanner: "/* three.js, Copyright 2010-2026 three.js authors, MIT licence: vendor/three-LICENSE.txt */" } },
  },
});
