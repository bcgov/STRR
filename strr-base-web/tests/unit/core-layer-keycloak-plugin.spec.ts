import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import { createKeycloakMock, importDefault, stubEnums, stubNuxt } from './helpers/layer'

const keycloak = createKeycloakMock()
const KeycloakConstructor = vi.fn(function () { return keycloak })
vi.mock('keycloak-js', () => ({ default: KeycloakConstructor }))

const nuxt = stubNuxt()
// a fresh ref per test, so watchers left by earlier tests' plugin runs never fire
let idle = ref(false)
const openSessionExpiringModal = vi.fn()
vi.stubGlobal('useIdle', vi.fn(() => ({ idle })))
vi.stubGlobal('useConnectModals', () => ({ openSessionExpiringModal }))
await stubEnums()

type KeycloakPlugin = () => Promise<{ provide: { keycloak: unknown } }>
const keycloakPlugin = await importDefault<KeycloakPlugin>('plugins/01.keycloak.client.ts')

const REFRESH_INTERVAL = 30000
const IDLE_TIMEOUT = 1800000
const MODAL_TIMEOUT = 120000
const SESSION_EXPIRED_KEY = 'connect-session-expired'

describe('core layer keycloak plugin', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    vi.spyOn(console, 'info').mockImplementation(() => {})
    vi.spyOn(console, 'error').mockImplementation(() => {})
    sessionStorage.clear()
    idle = ref(false)
    Object.assign(keycloak, { authenticated: true, onTokenExpired: undefined })
    keycloak.init.mockResolvedValue(true)
    keycloak.updateToken.mockResolvedValue(true)
    keycloak.isTokenExpired.mockReturnValue(false)
    nuxt.route.meta = {}
    nuxt.runtimeConfig.public = {
      keycloakAuthUrl: 'https://auth.example/auth',
      keycloakRealm: 'bcregistry',
      keycloakClientId: 'strr-web',
      tokenRefreshInterval: REFRESH_INTERVAL,
      tokenMinValidity: 120000,
      sessionIdleTimeout: IDLE_TIMEOUT,
      sessionExpiredModalTimeout: MODAL_TIMEOUT
    }
  })

  afterEach(() => {
    vi.clearAllTimers()
    vi.useRealTimers()
  })

  it('creates keycloak from the runtime config, initializes it and provides it as $keycloak', async () => {
    const result = await keycloakPlugin()

    expect(KeycloakConstructor).toHaveBeenCalledWith({
      url: 'https://auth.example/auth',
      realm: 'bcregistry',
      clientId: 'strr-web'
    })
    expect(keycloak.init).toHaveBeenCalledWith({ onLoad: 'check-sso', responseMode: 'query', pkceMethod: 'S256' })
    expect(useIdle).toHaveBeenCalledWith(IDLE_TIMEOUT)
    expect(result.provide.keycloak).toBe(keycloak)
  })

  it('still provides keycloak when initialization fails', async () => {
    keycloak.init.mockRejectedValue(new Error('offline'))
    const result = await keycloakPlugin()
    expect(console.error).toHaveBeenCalledWith('Failed to initialize Keycloak adapter: ', expect.any(Error))
    expect(result.provide.keycloak).toBe(keycloak)
  })

  it('clears the session-expired flag once the user is authenticated', async () => {
    sessionStorage.setItem(SESSION_EXPIRED_KEY, 'true')
    await keycloakPlugin()
    expect(sessionStorage.getItem(SESSION_EXPIRED_KEY)).toBeNull()
  })

  describe('when the token expires', () => {
    it('refreshes it with the configured minimum validity (in seconds)', async () => {
      await keycloakPlugin()
      await keycloak.onTokenExpired!()
      expect(keycloak.updateToken).toHaveBeenCalledWith(120)
      expect(keycloak.logout).not.toHaveBeenCalled()
    })

    it('logs out if the refresh fails', async () => {
      keycloak.updateToken.mockRejectedValue(new Error('expired'))
      await keycloakPlugin()
      await keycloak.onTokenExpired!()
      expect(keycloak.logout).toHaveBeenCalled()
    })
  })

  describe('scheduled token refresh', () => {
    it('refreshes a token that is about to expire, then keeps checking', async () => {
      keycloak.isTokenExpired.mockReturnValue(true)
      await keycloakPlugin()

      await vi.advanceTimersByTimeAsync(REFRESH_INTERVAL)
      expect(keycloak.isTokenExpired).toHaveBeenCalledWith(120)
      expect(keycloak.updateToken).toHaveBeenCalledTimes(1)

      await vi.advanceTimersByTimeAsync(REFRESH_INTERVAL)
      expect(keycloak.updateToken).toHaveBeenCalledTimes(2)
    })

    it('does not refresh a token that is still valid', async () => {
      await keycloakPlugin()
      await vi.advanceTimersByTimeAsync(REFRESH_INTERVAL)
      expect(keycloak.isTokenExpired).toHaveBeenCalled()
      expect(keycloak.updateToken).not.toHaveBeenCalled()
    })

    it('logs out if a scheduled refresh fails', async () => {
      keycloak.isTokenExpired.mockReturnValue(true)
      keycloak.updateToken.mockRejectedValue(new Error('expired'))
      await keycloakPlugin()
      await vi.advanceTimersByTimeAsync(REFRESH_INTERVAL)
      expect(keycloak.logout).toHaveBeenCalled()
    })

    it('stops once the user logs out', async () => {
      await keycloakPlugin()
      keycloak.authenticated = false
      await vi.advanceTimersByTimeAsync(REFRESH_INTERVAL * 3)
      expect(keycloak.isTokenExpired).not.toHaveBeenCalled()
    })

    it('does not start for an anonymous user', async () => {
      keycloak.authenticated = false
      await keycloakPlugin()
      await vi.advanceTimersByTimeAsync(REFRESH_INTERVAL * 3)
      expect(keycloak.isTokenExpired).not.toHaveBeenCalled()
    })
  })

  describe('when the user goes idle', () => {
    async function goIdle () {
      await keycloakPlugin()
      idle.value = true
      await nextTick()
    }

    it('opens the session-expiring modal', async () => {
      await goIdle()
      expect(openSessionExpiringModal).toHaveBeenCalledWith(expect.any(Function))
      expect(keycloak.logout).not.toHaveBeenCalled()
    })

    it('runs the page\'s onBeforeSessionExpired, flags the expiry and logs out once the modal times out', async () => {
      const onBeforeSessionExpired = vi.fn().mockResolvedValue(undefined)
      nuxt.route.meta.onBeforeSessionExpired = onBeforeSessionExpired
      await goIdle()

      await vi.advanceTimersByTimeAsync(MODAL_TIMEOUT - 1)
      expect(keycloak.logout).not.toHaveBeenCalled()

      await vi.advanceTimersByTimeAsync(1)
      expect(onBeforeSessionExpired).toHaveBeenCalled()
      expect(sessionStorage.getItem(SESSION_EXPIRED_KEY)).toBe('true')
      expect(keycloak.logout).toHaveBeenCalled()
    })

    it('does not log out if the user closes the modal in time', async () => {
      await goIdle()
      const closeModal = openSessionExpiringModal.mock.calls[0]![0] as () => void
      closeModal()
      await vi.advanceTimersByTimeAsync(MODAL_TIMEOUT * 2)
      expect(keycloak.logout).not.toHaveBeenCalled()
    })

    it('uses the page\'s sessionExpiredFn instead of the modal when there is one', async () => {
      const sessionExpiredFn = vi.fn().mockResolvedValue(undefined)
      nuxt.route.meta.sessionExpiredFn = sessionExpiredFn
      await goIdle()
      expect(sessionExpiredFn).toHaveBeenCalled()
      expect(openSessionExpiringModal).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(MODAL_TIMEOUT * 2)
      expect(keycloak.logout).not.toHaveBeenCalled()
    })
  })
})
