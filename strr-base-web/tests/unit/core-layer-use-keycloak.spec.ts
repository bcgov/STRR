import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createKeycloakMock, importLayerFile, stubEnums, stubNuxt } from './helpers/layer'

const nuxt = stubNuxt()
const keycloak = createKeycloakMock()
const resetPiniaStores = vi.fn()
vi.stubGlobal('resetPiniaStores', resetPiniaStores)
await stubEnums()

const { useKeycloak } = await importLayerFile('composables/useKeycloak.ts')

const LOGIN_REDIRECT_KEY = 'sbc-connect-login-redirect-url'
const LOGOUT_REDIRECT_KEY = 'sbc-connect-logout-redirect-url'

describe('core layer useKeycloak', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    nuxt.nuxtApp.$keycloak = keycloak
    Object.assign(keycloak, { authenticated: true, token: 'test-token', tokenParsed: undefined })
  })

  describe('login', () => {
    it('uses the given redirect first', async () => {
      sessionStorage.setItem(LOGIN_REDIRECT_KEY, 'https://stored/')
      await useKeycloak().login('bcsc', 'https://given/')
      expect(keycloak.login).toHaveBeenCalledWith({ idpHint: 'bcsc', redirectUri: 'https://given/' })
    })

    it('then the stored login redirect', async () => {
      useKeycloak().setLoginRedirectUrl('https://stored/')
      await useKeycloak().login('bceid')
      expect(keycloak.login).toHaveBeenCalledWith({ idpHint: 'bceid', redirectUri: 'https://stored/' })
    })

    it('then the current page', async () => {
      await useKeycloak().login('idir')
      expect(keycloak.login).toHaveBeenCalledWith({ idpHint: 'idir', redirectUri: window.location.href })
    })
  })

  describe('logout', () => {
    it('resets the stores and uses the given redirect first', async () => {
      sessionStorage.setItem(LOGOUT_REDIRECT_KEY, 'https://stored/')
      await useKeycloak().logout('https://given/')
      expect(resetPiniaStores).toHaveBeenCalled()
      expect(keycloak.logout).toHaveBeenCalledWith({ redirectUri: 'https://given/' })
    })

    it('then the stored logout redirect, then the current page', async () => {
      useKeycloak().setLogoutRedirectUrl('https://stored/')
      await useKeycloak().logout()
      expect(keycloak.logout).toHaveBeenLastCalledWith({ redirectUri: 'https://stored/' })

      useKeycloak().clearLogoutRedirectUrl()
      await useKeycloak().logout()
      expect(keycloak.logout).toHaveBeenLastCalledWith({ redirectUri: window.location.href })
    })
  })

  it('clears the stored login redirect', () => {
    useKeycloak().setLoginRedirectUrl('https://stored/')
    useKeycloak().clearLoginRedirectUrl()
    expect(sessionStorage.getItem(LOGIN_REDIRECT_KEY)).toBeNull()
  })

  it('reports whether the user is authenticated', () => {
    expect(useKeycloak().isAuthenticated.value).toBe(true)
    keycloak.authenticated = false
    expect(useKeycloak().isAuthenticated.value).toBe(false)
    nuxt.nuxtApp.$keycloak = undefined
    expect(useKeycloak().isAuthenticated.value).toBe(false)
  })

  it('maps the token to the user', () => {
    expect(useKeycloak().kcUser.value).toEqual({})
    keycloak.tokenParsed = {
      firstname: 'Pat',
      lastname: 'Lee',
      name: 'Pat Lee',
      username: 'plee@bcsc',
      email: 'pat@example.com',
      sub: 'guid-1',
      loginSource: 'BCSC',
      realm_access: { roles: ['public_user'] }
    }
    expect(useKeycloak().kcUser.value).toEqual({
      firstName: 'Pat',
      lastName: 'Lee',
      fullName: 'Pat Lee',
      userName: 'plee@bcsc',
      email: 'pat@example.com',
      keycloakGuid: 'guid-1',
      loginSource: 'BCSC',
      roles: ['public_user']
    })
  })

  it('defaults missing guid and roles in the token', () => {
    keycloak.tokenParsed = { firstname: 'Pat' }
    expect(useKeycloak().kcUser.value).toMatchObject({ keycloakGuid: '', roles: [] })
  })

  describe('getToken', () => {
    it('refreshes the token if it expires within 30 seconds, and returns it', async () => {
      expect(await useKeycloak().getToken()).toBe('test-token')
      expect(keycloak.updateToken).toHaveBeenCalledWith(30)
    })

    it('forces a refresh when asked', async () => {
      await useKeycloak().getToken(true)
      expect(keycloak.updateToken).toHaveBeenCalledWith(-1)
    })

    it('returns undefined if the refresh fails', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => {})
      keycloak.updateToken.mockRejectedValueOnce(new Error('expired'))
      expect(await useKeycloak().getToken()).toBeUndefined()
    })
  })
})
