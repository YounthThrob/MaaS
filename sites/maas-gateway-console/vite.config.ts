import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

const gatewayTarget = process.env.VITE_GATEWAY_URL || "http://127.0.0.1:8080"

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    proxy: {
      "/admin": { target: gatewayTarget, changeOrigin: true },
      "/v1": { target: gatewayTarget, changeOrigin: true },
      "/health": { target: gatewayTarget, changeOrigin: true },
      "/metrics": { target: gatewayTarget, changeOrigin: true },
    },
  },
})
