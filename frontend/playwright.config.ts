import { defineConfig } from '@playwright/test'

// Default: the kind stack of k8s/README.md (Traefik on port 80, SPA + /api/v2).
export default defineConfig({
  testDir: 'e2e',
  // Throttled playback is slow; one test at a time so they do not share the link.
  workers: 1,
  timeout: 90_000,
  use: { baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1' },
  projects: [{ name: 'chromium', use: { browserName: 'chromium' } }],
})
