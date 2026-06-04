import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The web GUI is a thin client: it only fetches JSON from the backend's REST
// API. To keep the browser making same-origin requests (and avoid configuring
// CORS on the backend), the dev server proxies every /api/* call to the running
// backend, stripping the /api prefix. So the app calls `/api/graph` and the
// backend sees `/graph`.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.js",
  },
});
