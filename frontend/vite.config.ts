import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { viteSingleFile } from "vite-plugin-singlefile";
import { fileURLToPath } from "node:url";

// One self-contained page: render.py fills its __TOKENS__ and the production CSP allows only inline
// scripts and styles, so nothing may be emitted as a separate file.
// Vite hoists the app into <head>, where 300 KB (gzip) of script would hold back the first paint: it goes where
// index.html says <!--app-->, after the data it starts on, and async so it runs before the rest has arrived.
const appInBody = {
  name: "app-in-body", enforce: "post" as const,
  generateBundle: { order: "post" as const, handler(_: unknown, bundle: Record<string, { source?: unknown }>) {
    const page = bundle["index.html"];
    let app = "";
    const html = String(page.source).replace(/<script type="module"[^>]*>([\s\S]*?)<\/script>/, (_all, body: string) => { app = body; return ""; });
    if (!app || !html.includes("<!--app-->")) throw new Error("index.html: no app script or no <!--app--> mark");
    page.source = html.replace("<!--app-->", () => `<script type="module" async>${app}</script>`);
  } },
};

export default defineConfig({
  base: "./",
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  plugins: [react(), tailwindcss(), viteSingleFile(), appInBody],
  build: {
    outDir: "../meshinsight/web/app",
    emptyOutDir: true,
    assetsInlineLimit: 100_000_000,
    modulePreload: { polyfill: false },   // one script in one page: nothing to preload
    target: "es2022",
    license: { fileName: "licenses.txt" },   // the packages in the page ask for their notices, which minifying drops
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
