import { defineConfig, devices } from '@playwright/test'

// Runs against an already-running demo preview at BASE_URL (claude-queue sets it to the preview's browser URL).
const baseURL = process.env.BASE_URL
if (!baseURL) throw new Error('Set BASE_URL to a running demo preview, e.g. BASE_URL=http://127.0.0.1:18100')

export default defineConfig({
  testDir: './tests',
  timeout: 60_000,
  expect: { timeout: 20_000 },
  retries: 1,
  workers: 2,
  reporter: [['list']],
  use: { baseURL, trace: 'off', screenshot: 'off', video: 'off' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
})
