import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/chat": "http://127.0.0.1:8000",
      "/agent": "http://127.0.0.1:8000",
      "/project-files": "http://127.0.0.1:8000",
      "/suggest-change": "http://127.0.0.1:8000",
      "/approve-change": "http://127.0.0.1:8000",
      "/reject-change": "http://127.0.0.1:8000",
      "/undo-change": "http://127.0.0.1:8000",
      "/preview": "http://127.0.0.1:8000"
    }
  }
});
