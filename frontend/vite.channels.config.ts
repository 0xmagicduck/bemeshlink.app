import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

// The script of the channels page, apart from the dashboard: a classic script render.py puts in the page. Not minified,
// so that anybody can check in the page itself what it does with a key.
export default defineConfig({
  publicDir: false,
  build: {
    outDir: "../meshinsight/web",
    emptyOutDir: false,
    minify: false,
    target: "es2022",
    lib: { entry: fileURLToPath(new URL("./src/pages/channels.js", import.meta.url)), formats: ["iife"], name: "CHANNELS", fileName: () => "channels.js" },
  },
});
