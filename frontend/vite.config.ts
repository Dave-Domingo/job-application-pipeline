import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // The app code only ever calls relative /api/... paths (2026-08-06
    // cloud migration) since in Docker
    // and production, FastAPI serves the frontend and API from the same
    // origin. During native local dev this Vite server and the FastAPI
    // backend are still two separate processes/ports, so this proxy makes
    // that same relative-path code reach the real backend transparently
    // instead of 404ing against Vite's own dev server.
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
