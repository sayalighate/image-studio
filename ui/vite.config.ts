import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// base "./" keeps asset URLs relative, so the app works under any prefix (for example /studio/ui/).
export default defineConfig({
  base: "./",
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  server: { proxy: { "/v1": "http://127.0.0.1:8000", "/health": "http://127.0.0.1:8000" } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    css: false,
  },
});
