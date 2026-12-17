import { defineConfig } from '@playwright/test'

const target = process.env.STRR_PAYMENT_ENV ?? (process.argv.includes('--list') ? 'test' : undefined)
if (target !== 'test' && target !== 'uat') {
  throw new Error('Set STRR_PAYMENT_ENV to test or uat.')
}

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: 'platform-payment.manual.ts',
  timeout: 5 * 60_000,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  preserveOutput: 'never',
  use: {
    baseURL: `https://${target}.platform.shorttermrental.registry.gov.bc.ca`,
    channel: 'chrome',
    trace: 'off',
    screenshot: 'off',
    video: 'off'
  }
})
