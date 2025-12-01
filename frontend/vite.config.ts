import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/doc2podcast/static", emptyOutDir: true },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (request) => {
            request.setHeader("Origin", "http://127.0.0.1:8000");
          });
        },
      },
    },
  },
  test: {
    include: ["src/**/*.test.tsx"],
    environment: "jsdom",
    setupFiles: "./src/setupTests.ts",
    css: true,
  },
});
