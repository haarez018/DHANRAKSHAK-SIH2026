import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies /api -> backend so the frontend has one origin and no
// CORS surprises. Override the backend with VITE_API_TARGET if needed.
const API_TARGET = process.env.VITE_API_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: API_TARGET,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/api/, ""),
      },
    },
  },
});
