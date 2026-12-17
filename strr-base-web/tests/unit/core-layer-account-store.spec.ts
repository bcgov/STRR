import { createPinia, defineStore, setActivePinia } from 'pinia'
import { createPersistedState } from 'pinia-plugin-persistedstate'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick, ref } from 'vue'
import { importLayerFile, stubEnums, stubNuxt } from './helpers/layer'

const nuxt = stubNuxt()
const authApi = vi.fn()
const isAuthenticated = ref(true)
const kcUser = ref<Record<string, any>>({})
vi.stubGlobal('defineStore', defineStore)
vi.stubGlobal('useKeycloak', () => ({ isAuthenticated, kcUser }))
vi.stubGlobal('logFetchError', vi.fn())
await stubEnums()

const { useConnectAccountStore } = await importLayerFile('stores/connect-account.ts')

const STORE_ID = 'nuxt-core-connect-account-store'
const accountA = { id: '100', label: 'Account A', type: 'ACCOUNT', accountType: 'BASIC', accountStatus: 'ACTIVE' }
const accountB = { id: '200', label: 'Account B', type: 'ACCOUNT', accountType: 'PREMIUM', accountStatus: 'ACTIVE' }

describe('core layer account store', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    // as nuxt.config sets piniaPluginPersistedstate.storage; pinia applies plugins once installed in an app
    const pinia = createPinia()
    pinia.use(createPersistedState({ storage: sessionStorage }))
    createApp({}).use(pinia)
    setActivePinia(pinia)
    nuxt.nuxtApp.$authApi = authApi
    nuxt.nuxtApp.$keycloak = { token: 'test-token' }
    nuxt.route.path = '/en-CA/dashboard'
    nuxt.runtimeConfig.public = { authWebURL: 'https://auth-web/', baseUrl: 'https://strr/' }
    isAuthenticated.value = true
    kcUser.value = { keycloakGuid: 'guid-1', firstName: 'Pat', lastName: 'Lee', loginSource: 'BCSC', roles: [] }
  })

  describe('accounts', () => {
    it('loads the user\'s accounts (not other settings) and selects the first', async () => {
      authApi.mockResolvedValue([accountA, { id: 'x', type: 'USER_PROFILE' }, accountB])
      const store = useConnectAccountStore()
      await store.setAccountInfo()
      expect(authApi).toHaveBeenCalledWith('/users/guid-1/settings', expect.anything())
      expect(store.userAccounts).toEqual([accountA, accountB])
      expect(store.currentAccount).toEqual(accountA)
      expect(store.currentAccountName).toBe('Account A')
    })

    it('keeps the current account if the user still has it', async () => {
      authApi.mockResolvedValue([accountA, accountB])
      const store = useConnectAccountStore()
      store.currentAccount = accountB
      await store.setAccountInfo()
      expect(store.currentAccount).toEqual(accountB)
    })

    it('switches to another of the user\'s accounts, and ignores unknown ids', async () => {
      authApi.mockResolvedValue([accountA, accountB])
      const store = useConnectAccountStore()
      await store.setAccountInfo()
      store.switchCurrentAccount('200')
      expect(store.currentAccount).toEqual(accountB)
      store.switchCurrentAccount('999')
      expect(store.currentAccount).toEqual(accountB)
      expect(store.isCurrentAccount(200)).toBe(true)
    })

    it('records an error when the accounts cannot be loaded', async () => {
      authApi.mockImplementation((_url: string, options: { onResponseError: (ctx: unknown) => void }) => {
        options.onResponseError({ response: { status: 503, _data: { message: 'down', detail: 'try later' } } })
        return Promise.reject(new Error('503'))
      })
      const store = useConnectAccountStore()
      expect(await store.getUserAccounts('guid-1')).toBeUndefined()
      expect(store.errors).toEqual([
        { statusCode: 503, message: 'down', detail: 'try later', category: 'account-list' }
      ])
    })

    it('loads the pending approval count for the account', async () => {
      authApi.mockResolvedValue({ count: 3 })
      const store = useConnectAccountStore()
      await store.getPendingApprovalCount(100, 'guid-1')
      expect(authApi).toHaveBeenCalledWith('/users/guid-1/org/100/notifications', expect.anything())
      expect(store.pendingApprovalCount).toBe(3)
    })
  })

  describe('user name', () => {
    it('comes from the token for BC Services Card users', async () => {
      const store = useConnectAccountStore()
      await store.setUserName()
      expect(store.userFullName).toBe('Pat Lee')
      expect(authApi).not.toHaveBeenCalled()
    })

    it('comes from the auth profile for BCeID users, after updating it', async () => {
      kcUser.value = { ...kcUser.value, loginSource: 'BCEID' }
      authApi.mockImplementation((url: string) => Promise.resolve(
        url === '/users' ? {} : { firstName: 'Sam', lastName: 'Ng' }
      ))
      const store = useConnectAccountStore()
      await store.setUserName()
      expect(authApi).toHaveBeenCalledWith('/users', { method: 'POST', body: { isLogin: true } })
      expect(authApi).toHaveBeenCalledWith('/users/@me', { headers: { Authorization: 'Bearer test-token' } })
      expect(store.userFullName).toBe('Sam Ng')
    })
  })

  describe('roles', () => {
    it('hasRoles matches the account type or a user role', () => {
      const store = useConnectAccountStore()
      store.currentAccount = accountB
      expect(store.hasRoles(['PREMIUM'])).toBe(true)
      expect(store.hasRoles(['staff'])).toBe(false)
      kcUser.value = { ...kcUser.value, roles: ['staff'] }
      expect(store.hasRoles(['staff'])).toBe(true)
    })

    it('isStaffOrSbcStaff is true for staff accounts or the staff role, when logged in', () => {
      const store = useConnectAccountStore()
      store.currentAccount = { ...accountA, accountType: 'STAFF' }
      expect(store.isStaffOrSbcStaff).toBe(true)
      store.currentAccount = accountA
      expect(store.isStaffOrSbcStaff).toBe(false)
      kcUser.value = { ...kcUser.value, roles: ['staff'] }
      expect(store.isStaffOrSbcStaff).toBe(true)
      isAuthenticated.value = false
      expect(store.isStaffOrSbcStaff).toBe(false)
    })
  })

  describe('checkAccountStatus', () => {
    it.each(['NSF_SUSPENDED', 'SUSPENDED'])('sends a %s account to the account-freeze page', async (accountStatus) => {
      const store = useConnectAccountStore()
      store.currentAccount = { ...accountA, accountStatus }
      await store.checkAccountStatus()
      expect(nuxt.navigateTo).toHaveBeenCalledWith('https://auth-web//account-freeze', { external: true })
    })

    it('sends an account pending staff review to the pending approval page', async () => {
      const store = useConnectAccountStore()
      store.currentAccount = { ...accountA, accountStatus: 'PENDING_STAFF_REVIEW' }
      await store.checkAccountStatus()
      expect(nuxt.navigateTo)
        .toHaveBeenCalledWith('https://auth-web//pendingapproval/AccountA/true', { external: true })
    })

    it.each([
      ['SUSPENDED', '/en-CA/return-cc-payment'],
      ['NSF_SUSPENDED', '/en-CA/signout'],
      ['PENDING_STAFF_REVIEW', '/en-CA/setup-non-bcsc-account'],
      ['ACTIVE', '/en-CA/dashboard']
    ])('leaves a %s account on %s', async (accountStatus, path) => {
      nuxt.route.path = path
      const store = useConnectAccountStore()
      store.currentAccount = { ...accountA, accountStatus }
      await store.checkAccountStatus()
      expect(nuxt.navigateTo).not.toHaveBeenCalled()
    })
  })

  it('persists the account to sessionStorage and $reset clears it', async () => {
    authApi.mockResolvedValue([accountA, accountB])
    const store = useConnectAccountStore()
    await store.setAccountInfo()
    await nextTick() // the persistence plugin writes after the state change is flushed
    expect(JSON.parse(sessionStorage.getItem(STORE_ID)!).currentAccount).toEqual(accountA)

    store.pendingApprovalCount = 5
    store.$reset()
    expect(store.currentAccount).toEqual({})
    expect(store.userAccounts).toEqual([])
    expect(store.pendingApprovalCount).toBe(0)
  })
})
