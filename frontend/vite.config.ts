import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the browser calls /api/... on the Vite server, which forwards to FastAPI.
// Same origin for the browser, so no CORS setup is needed.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
  },
});
