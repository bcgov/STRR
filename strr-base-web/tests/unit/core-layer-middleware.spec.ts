import { describe, expect, it, vi } from 'vitest'
import { importDefault, stubNuxt } from './helpers/layer'

stubNuxt()
const launchdarklyStore = { init: vi.fn() }
vi.stubGlobal('useConnectLaunchdarklyStore', () => launchdarklyStore)

type Route = { path: string, fullPath: string, hash: string, query: Record<string, string> }
const setupLaunchdarkly = await importDefault<() => void>('middleware/02.setup-launchdarkly.global.ts')
const keycloakParams = await importDefault<(to: Route) => void>('middleware/03.keycloak-params.global.ts')

function routeTo (fullPath: string): Route {
  const [pathAndQuery, hash = ''] = fullPath.split('#')
  const [path, query = ''] = pathAndQuery!.split('?')
  return { path: path!, fullPath, hash: hash ? `#${hash}` : '', query: Object.fromEntries(new URLSearchParams(query)) }
}

describe('core layer global middleware', () => {
  it('02.setup-launchdarkly initializes LaunchDarkly', () => {
    setupLaunchdarkly()
    expect(launchdarklyStore.init).toHaveBeenCalled()
  })

  it.each([
    ['/en-CA/dashboard?state=s&session_state=ss&code=c&iss=https%3A%2F%2Fkc', '/en-CA/dashboard'],
    ['/en-CA/dashboard?error=login_required', '/en-CA/dashboard'],
    ['/en-CA/dashboard?code=c&returnUrl=%2Fen-CA%2Fapp&idp=bcsc', '/en-CA/dashboard?returnUrl=%2Fen-CA%2Fapp&idp=bcsc'],
    ['/en-CA/dashboard?tab=2', '/en-CA/dashboard?tab=2']
  ])('03.keycloak-params removes the keycloak login params from %s', (from, expected) => {
    const to = routeTo(from)
    keycloakParams(to)
    expect(to.fullPath).toBe(expected)
  })

  // existing bug, kept as-is by REGBACKLOG-465
  it('03.keycloak-params keeps the hash in the last query param too', () => {
    // the middleware parses everything after '?' as the query, including '#top'
    const to = routeTo('/en-CA/dashboard?code=c&idp=bcsc#top')
    keycloakParams(to)
    expect(to.fullPath).toBe('/en-CA/dashboard?idp=bcsc%23top#top')
  })
})
