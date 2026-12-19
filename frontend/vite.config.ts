import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { viteSingleFile } from "vite-plugin-singlefile";
import { fileURLToPath } from "node:url";

// One self-contained page: render.py fills its __TOKENS__ and the production CSP allows only inline
// scripts and styles, so nothing may be emitted as a separate file.
export default defineConfig({
  base: "./",
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  plugins: [react(), tailwindcss(), viteSingleFile()],
  build: {
    outDir: "../meshinsight/web/app",
    emptyOutDir: true,
    assetsInlineLimit: 100_000_000,
    target: "es2022",
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
