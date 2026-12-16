import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    {
      name: "office-notices",
      generateBundle() {
        const licenses = [
          "react/LICENSE",
          "react-dom/LICENSE",
          "scheduler/LICENSE",
          "lucide-react/LICENSE",
          "@fontsource-variable/geist/LICENSE",
          "tailwindcss/LICENSE",
          "@tauri-apps/api/LICENSE-MIT",
          "@tauri-apps/plugin-dialog/LICENSE.spdx",
          "@tauri-apps/plugin-notification/LICENSE.spdx",
        ];
        this.emitFile({
          type: "asset",
          fileName: "notices.txt",
          source: licenses
            .map(
              (file) =>
                file + "\n" + readFileSync("node_modules/" + file, "utf8"),
            )
            .join("\n"),
        });
      },
    },
  ],
  build: {
    outDir: "../src/mobile_harness/ui/static",
    emptyOutDir: true,
    target: "es2022",
  },
});
