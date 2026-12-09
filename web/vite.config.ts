import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const backend = process.env.VOXMANCER_WEB_PROXY ?? "http://127.0.0.1:8080";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": backend,
      "/v1": backend,
      "/health": backend,
      "/ready": backend,
      "/metrics": backend,
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    globals: true,
    css: true,
    restoreMocks: true,
  },
});
