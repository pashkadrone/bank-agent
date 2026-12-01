import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import basicSsl from '@vitejs/plugin-basic-ssl'

// /api/*  → API агента (uv run tasks.py agent, :8001)
// /bank/* → mock-банк (uv run tasks.py bank, :8000) — нужно для панели демо-сбоев (/bank/_admin/...)
// LAN_HTTPS=1 (uv run tasks.py dev --lan): https с самоподписанным сертификатом — иначе по http://<IP>
// браузер не даёт микрофон (голосовой ввод). На localhost https не нужен.
declare const process: { env: Record<string, string | undefined> } // типы Node для конфига не ставим
const lanHttps = process.env.LAN_HTTPS === '1'

export default defineConfig({
  plugins: [react(), ...(lanHttps ? [basicSsl()] : [])],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8001',
      '/bank': { target: 'http://127.0.0.1:8000', rewrite: (p) => p.replace(/^\/bank/, '') },
    },
  },
})
