import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      // backend stays local (AD-8.2) - no external origins
      '/api': { target: 'http://localhost:8000', ws: true },  // ws: live feed (WebSocket)
    },
  },
})
