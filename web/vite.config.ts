import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The API runs on port 8000 in development. The proxy keeps the browser on one origin, so
// session and CSRF cookies behave as they do in production behind nginx.
const api = { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: api },
  preview: { port: 4173, proxy: api },
  build: { outDir: "dist", sourcemap: false, target: "es2022" },
});
