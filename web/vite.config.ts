import { defineConfig } from "vite";

// The dev server proxies the API so the browser always talks to one origin;
// in production the Python app serves `web/dist` itself.
export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
