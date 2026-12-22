import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
const API = process.env.PM_API || 'http://localhost:8000'
export default defineConfig({
  plugins: [react()],
  server: { proxy: Object.fromEntries(['/api', '/media', '/video', '/maps', '/uploads', '/ws'].map(p => [p, { target: API, ws: p === '/ws' }])) },
})
