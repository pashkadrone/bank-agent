import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// /api/*  → API агента (uv run tasks.py agent, :8001)
// /bank/* → mock-банк (uv run tasks.py bank, :8000) — нужно для панели демо-сбоев (/bank/_admin/...)
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8001',
      '/bank': { target: 'http://127.0.0.1:8000', rewrite: (p) => p.replace(/^\/bank/, '') },
    },
  },
})
