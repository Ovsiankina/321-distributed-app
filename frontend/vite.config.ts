import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // e2e/ belongs to Playwright.
  test: { include: ['src/**/*.test.ts'] },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
    },
  },
})
