import { afterEach, describe, expect, it, vi } from 'vitest'
import { buildLoginRedirectUrl } from '../../app/utils/login-redirect'

vi.stubGlobal('defineNuxtPlugin', (plugin: unknown) => plugin)
const { default: previewBaseUrl } = await import('../../app/plugins/00.preview-base-url.client')

const runPlugin = previewBaseUrl as unknown as () => void
const localUrl = 'http://localhost:3000/'

function loadConfig (origin: string, baseUrl = localUrl) {
  const config = { public: { baseUrl } }
  vi.stubGlobal('window', { location: new URL(origin) })
  vi.stubGlobal('useRuntimeConfig', () => config)
  runPlugin()
  return config.public.baseUrl
}

afterEach(() => vi.unstubAllGlobals())

describe('preview base URL', () => {
  it.each([
    ['examiner', '/en-CA/dashboard'],
    ['hosts', '/en-CA/dashboard?accountId=123'],
    ['platform', '/en-CA/platform/dashboard'],
    ['strata-hotel', '/en-CA/strata-hotel/dashboard']
  ])('keeps %s sign-in on the PR preview', (site, path) => {
    const origin = `https://strr-${site}-dev--pr-123-abc12345.web.app`
    const baseUrl = loadConfig(origin)
    expect(baseUrl).toBe(`${origin}/`)
    expect(buildLoginRedirectUrl(baseUrl, 'en-CA', '/dashboard', path, false)).toBe(origin + path)
  })

  it.each([
    'http://localhost:3000',
    'https://strr-examiner-dev.web.app',
    'http://strr-examiner-dev--pr-123-abc12345.web.app',
    'https://strr-examiner-dev--pr-123-abc12345.web.app.example.org',
    'https://other-dev--pr-123-abc12345.web.app'
  ])('leaves the local default alone on %s', (origin) => {
    expect(loadConfig(origin)).toBe(localUrl)
  })

  it('preserves an explicitly configured deployment URL', () => {
    const configured = 'https://dev.host.shorttermrental.registry.gov.bc.ca/'
    expect(loadConfig('https://strr-hosts-dev--pr-123-abc12345.web.app', configured)).toBe(configured)
  })
})
