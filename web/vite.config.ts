import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// /api/*  → API агента (make agent, :8001)
// /bank/* → mock-банк (make bank, :8000) — нужно для панели демо-сбоев (/bank/_admin/...)
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8001',
      '/bank': { target: 'http://localhost:8000', rewrite: (p) => p.replace(/^\/bank/, '') },
    },
  },
})
