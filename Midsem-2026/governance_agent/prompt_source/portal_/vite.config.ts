import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// /api is proxied to this project's FastAPI backend on port 8011.
export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5174, strictPort: true, proxy: { "/api": "http://127.0.0.1:8011" } },
});

