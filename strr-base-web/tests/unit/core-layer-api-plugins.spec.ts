import { beforeEach, describe, expect, it, vi } from 'vitest'
import { importDefault, stubNuxt } from './helpers/layer'

interface FetchOptions {
  baseURL: string
  onRequest: (ctx: { options: { headers?: unknown } }) => void
  onResponseError: (ctx: { response: { status: number } }) => Promise<void>
}

const nuxt = stubNuxt()
vi.stubGlobal('$fetch', { create: vi.fn((options: FetchOptions) => options) })
vi.stubGlobal('useConnectAccountStore', () => ({ currentAccount: { id: '1234' } }))

const authApiPlugin = await importDefault<() => { provide: { authApi: FetchOptions } }>('plugins/auth-api.ts')
const payApiPlugin = await importDefault<() => { provide: { payApi: FetchOptions } }>('plugins/pay-api.ts')

const plugins = {
  authApi: () => authApiPlugin().provide.authApi,
  payApi: () => payApiPlugin().provide.payApi
}

/** The headers onRequest sets, for each way a caller can pass headers. */
function headersSentWith (api: FetchOptions) {
  const asObject = { options: { headers: undefined as Record<string, string> | undefined } }
  api.onRequest(asObject)
  const asArray = { options: { headers: [] as [string, string][] } }
  api.onRequest(asArray)
  const asHeaders = { options: { headers: new Headers() } }
  api.onRequest(asHeaders)
  return [
    asObject.options.headers,
    Object.fromEntries(asArray.options.headers),
    Object.fromEntries(asHeaders.options.headers)
  ]
}

describe('core layer API plugins', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    nuxt.nuxtApp.$keycloak = { token: 'test-token' }
    nuxt.runtimeConfig.public = { authApiURL: 'https://auth-api/v1', authApiKey: '', payApiURL: 'https://pay-api/v1' }
    nuxt.appConfig.connect = {
      core: {
        plugin: {
          authApi: { errorRedirect: { 401: '/auth-error' } },
          payApi: { errorRedirect: { 401: '/pay-error' } }
        }
      }
    }
  })

  it('point at the configured API URLs', () => {
    expect(plugins.authApi().baseURL).toBe('https://auth-api/v1')
    expect(plugins.payApi().baseURL).toBe('https://pay-api/v1')
  })

  it('$authApi sends the token and current account, in every header format', () => {
    for (const headers of headersSentWith(plugins.authApi())) {
      expect(headers).toEqual({ Authorization: 'Bearer test-token', 'Account-Id': '1234' })
    }
  })

  it('$authApi also sends the API key when one is configured', () => {
    nuxt.runtimeConfig.public.authApiKey = 'key-1'
    for (const headers of headersSentWith(plugins.authApi())) {
      expect(headers).toEqual({ Authorization: 'Bearer test-token', 'Account-Id': '1234', 'X-Apikey': 'key-1' })
    }
  })

  it('$payApi sends the token, in every header format', () => {
    for (const headers of headersSentWith(plugins.payApi())) {
      expect(headers).toEqual({ Authorization: 'Bearer test-token' })
    }
  })

  it.each([
    ['authApi', '/en-CA/auth-error'],
    ['payApi', '/en-CA/pay-error']
  ] as const)('$%s sends the user to the configured page on a 401, and only on a 401', async (name, page) => {
    const api = plugins[name]()
    await api.onResponseError({ response: { status: 500 } })
    expect(nuxt.navigateTo).not.toHaveBeenCalled()
    await api.onResponseError({ response: { status: 401 } })
    expect(nuxt.navigateTo).toHaveBeenCalledWith(page)
  })
})
