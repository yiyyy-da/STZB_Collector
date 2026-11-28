import { defineConfig } from '@playwright/test'

const baseURL = process.env.STZB_E2E_BASE_URL ?? 'http://127.0.0.1:8765'
export default defineConfig({
  testDir: './e2e',
  outputDir: process.env.STZB_E2E_BASE_URL ? '../.local/browser-mysql-results' : './test-results',
  workers: 1,
  timeout: 30000,
  use: {
    baseURL,
    channel: process.env.PLAYWRIGHT_CHANNEL,
    headless: true,
    trace: 'retain-on-failure',
  },
  webServer: process.env.STZB_E2E_BASE_URL
    ? undefined
    : {
        command: 'uv run --project .. --locked python ../scripts/serve_web_test.py',
        url: `${baseURL}/health`,
        reuseExistingServer: false,
        timeout: 30000,
      },
})
