import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import { importLayerFile, stubEnums, stubNuxt } from './helpers/layer'

const nuxt = stubNuxt()
const login = vi.fn()
const logout = vi.fn()
const isAuthenticated = ref(true)
const kcUser = ref<Record<string, any>>({})
const accountStore = reactive({
  currentAccount: {} as Record<string, any>,
  userAccounts: [] as Record<string, any>[],
  pendingApprovalCount: 0,
  switchCurrentAccount: vi.fn()
})
vi.stubGlobal('useKeycloak', () => ({ login, logout, isAuthenticated, kcUser }))
vi.stubGlobal('useConnectAccountStore', () => accountStore)
await stubEnums()

const { useConnectNav } = await importLayerFile('composables/useConnectNav.ts')

const AUTH_WEB = 'https://auth-web/'
const accountA = { id: '100', label: 'Account A', accountType: 'BASIC' }
const accountB = { id: '200', label: 'Account B', accountType: 'PREMIUM' }
const labels = (items: { label: string }[]) => items.map(item => item.label)

describe('core layer useConnectNav', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    nuxt.runtimeConfig.public = { authWebURL: AUTH_WEB, baseUrl: 'https://strr/', paymentPortalUrl: 'https://pay/' }
    nuxt.nuxtApp.$i18n = { t: (key: string) => key, locale: { value: 'en-CA' } }
    nuxt.appConfig.connect = {
      core: {
        login: { redirectPath: '', idps: ['bcsc', 'bceid', 'idir'] },
        header: { options: { unauthenticated: { loginMenu: true, whatsNew: false, createAccount: true } } }
      }
    }
    nuxt.route.meta = {}
    isAuthenticated.value = true
    kcUser.value = { loginSource: 'BCSC' }
    Object.assign(accountStore, { currentAccount: accountA, userAccounts: [accountA], pendingApprovalCount: 0 })
  })

  describe('logged-in menu', () => {
    it.each([
      ['BCSC', ['n/a', 'btn.editProfile', 'btn.logout']],
      ['BCEID', ['n/a', 'btn.editProfile', 'btn.logout']],
      ['IDIR', ['n/a', 'btn.logout']]
    ])('offers profile editing only to BCSC and BCeID users (%s)', (loginSource, expected) => {
      kcUser.value = { loginSource }
      expect(labels(useConnectNav().basicAccountOptions.value)).toEqual(expected)
    })

    it('logs out from the menu', () => {
      const logoutItem = useConnectNav().basicAccountOptions.value.at(-1)
      logoutItem.click()
      expect(logout).toHaveBeenCalled()
    })

    it('links to the account settings, plus transactions for premium and staff accounts', () => {
      expect(useConnectNav().accountSettingsOptions.value.map((item: { to?: string }) => item.to)).toEqual([
        undefined,
        `${AUTH_WEB}account/100/settings/account-info`,
        `${AUTH_WEB}account/100/settings/team-members`
      ])
      accountStore.currentAccount = accountB
      expect(useConnectNav().accountSettingsOptions.value.at(-1).to)
        .toBe(`${AUTH_WEB}account/200/settings/transactions`)
    })

    it('lists the accounts to switch to only when there is more than one', () => {
      expect(useConnectNav().switchAccountOptions.value).toEqual([])
      accountStore.userAccounts = [accountA, accountB]
      const options = useConnectNav().switchAccountOptions.value
      expect(labels(options)).toEqual(['n/a', 'Account A', 'Account B'])
      expect(options[1].icon).toBe('i-mdi-check')

      options[1].click()
      expect(accountStore.switchCurrentAccount).not.toHaveBeenCalled()
      options[2].click()
      expect(accountStore.switchCurrentAccount).toHaveBeenCalledWith('200')
    })

    it('lets the page block an account switch', () => {
      accountStore.userAccounts = [accountA, accountB]
      nuxt.route.meta.onAccountChange = vi.fn(() => false)
      useConnectNav().switchAccountOptions.value[2].click()
      expect(nuxt.route.meta.onAccountChange).toHaveBeenCalledWith(accountA, accountB)
      expect(accountStore.switchCurrentAccount).not.toHaveBeenCalled()
    })

    it.each([
      ['IDIR', 0],
      ['BCROS', 0],
      ['BCSC', 1]
    ])('offers account creation to %s users: %i item(s)', (loginSource, count) => {
      kcUser.value = { loginSource }
      expect(useConnectNav().createAccountOptions.value).toHaveLength(count)
    })

    it('groups the menu sections', () => {
      accountStore.userAccounts = [accountA, accountB]
      expect(useConnectNav().loggedInUserOptions.value).toHaveLength(4)
      kcUser.value = { loginSource: 'IDIR' }
      accountStore.userAccounts = [accountA]
      expect(useConnectNav().loggedInUserOptions.value).toHaveLength(2)
    })
  })

  describe('logged-out menu', () => {
    it('offers the configured login methods', () => {
      nuxt.appConfig.connect.core.login.idps = ['bcsc', 'idir']
      const [, methods] = useConnectNav().loggedOutUserOptions.value
      expect(labels(methods)).toEqual(['label.bcsc', 'label.idir'])
      methods[1].click()
      expect(login).toHaveBeenCalledWith('idir', undefined)
    })

    it('returns to the configured page after login', () => {
      nuxt.appConfig.connect.core.login.redirectPath = '/dashboard'
      useConnectNav().loggedOutUserOptions.value[1][0].click()
      expect(login).toHaveBeenCalledWith('bcsc', 'https://strr/en-CA/dashboard')
    })

    it('builds the mobile menu from the header options', () => {
      isAuthenticated.value = false
      const options = useConnectNav().loggedOutUserOptionsMobile.value
      expect(options).toHaveLength(3)
      expect(options.at(-1)[0].to).toBe(`${AUTH_WEB}choose-authentication-method`)

      nuxt.appConfig.connect.core.header.options.unauthenticated = {
        loginMenu: false, whatsNew: true, createAccount: false
      }
      expect(labels(useConnectNav().loggedOutUserOptionsMobile.value.flat())).toEqual(['btn.whatsNew'])
    })
  })

  it('creates accounts at the right auth-web page for the login state', () => {
    expect(useConnectNav().createAccountUrl()).toBe(`${AUTH_WEB}setup-account`)
    isAuthenticated.value = false
    expect(useConnectNav().createAccountUrl()).toBe(`${AUTH_WEB}choose-authentication-method`)
  })

  it('shows pending approvals, or that there are none', () => {
    expect(labels(useConnectNav().notificationsOptions.value[0])).toEqual(['notifications.none'])
    accountStore.pendingApprovalCount = 2
    expect(useConnectNav().notificationsOptions.value[0][0].to).toBe(`${AUTH_WEB}account/100/settings/team-members`)
  })

  it('handleExternalRedirect adds the account id and params', () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    useConnectNav().handleExternalRedirect('https://other/app', { tab: '2' }, '_blank')
    expect(String(open.mock.calls[0]![0])).toBe('https://other/app?accountid=100&tab=2')
    expect(open.mock.calls[0]![1]).toBe('_blank')
  })

  it('handlePaymentRedirect sends the user to the payment portal with a return URL', async () => {
    await useConnectNav().handlePaymentRedirect(987, '/application/return')
    const returnUrl = encodeURIComponent(`${window.location.origin}/en-CA/application/return`)
    expect(nuxt.navigateTo).toHaveBeenCalledWith(`https://pay/987/${returnUrl}`, { external: true })
  })
})
