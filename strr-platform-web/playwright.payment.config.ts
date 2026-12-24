import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: 'platform-payment.manual.ts',
  timeout: 10 * 60_000,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  preserveOutput: 'never',
  use: {
    channel: 'chrome',
    trace: 'off',
    screenshot: 'off',
    video: 'off'
  }
})
