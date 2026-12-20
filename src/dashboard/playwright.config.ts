import { defineConfig } from '@playwright/test'

const local = process.env.UI_TEST === '1'
const localURL = 'http://127.0.0.1:4173'

export default defineConfig({
  testDir: './tests',
  testMatch: local ? 'ui.spec.ts' : 'smoke.spec.ts',
  webServer: local ? {
    command: 'bun run start',
    env: { PORT: '4173', OTEL_SDK_DISABLED: 'true' },
    url: localURL + '/readyz',
  } : undefined,
  timeout: 30000,
  expect: {
    timeout: 5000,
  },
  use: {
    baseURL: local ? localURL : process.env.BASE_URL || 'https://dashboard.k8s.localhost',
    channel: process.env.PLAYWRIGHT_CHANNEL ?? 'chrome',
    ignoreHTTPSErrors: process.env.PLAYWRIGHT_IGNORE_HTTPS_ERRORS === '1',
    trace: 'off',
    screenshot: 'off',
  },
  reporter: [
    ['list'],
  ],
})
