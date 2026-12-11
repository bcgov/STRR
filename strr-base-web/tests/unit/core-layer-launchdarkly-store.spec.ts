import { createPinia, defineStore, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import { importLayerFile, stubNuxt } from './helpers/layer'

const handlers: Record<string, () => void> = {}
const ldClient = {
  on: vi.fn((event: string, handler: () => void) => { handlers[event] = handler }),
  allFlags: vi.fn(() => ({ 'enable-fee-gst': true })),
  variation: vi.fn((name: string) => `live:${name}`)
}
const initialize = vi.fn(() => ldClient)
vi.mock('launchdarkly-js-client-sdk', () => ({ initialize }))

const nuxt = stubNuxt()
const isAuthenticated = ref(false)
const kcUser = ref<Record<string, unknown>>({})
const accountStore = reactive({ currentAccount: {} as Record<string, unknown> })
vi.stubGlobal('defineStore', defineStore)
vi.stubGlobal('useKeycloak', () => ({ isAuthenticated, kcUser }))
vi.stubGlobal('useConnectAccountStore', () => accountStore)

const { useConnectLaunchdarklyStore } = await importLayerFile('stores/connect-launchdarkly.ts')

const ldOptions = { streaming: false, useReport: false, diagnosticOptOut: true }

describe('core layer LaunchDarkly store', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.spyOn(console, 'info').mockImplementation(() => {})
    setActivePinia(createPinia())
    nuxt.runtimeConfig.public = { ldClientId: 'ld-client', appName: 'strr-host-pm-web' }
    isAuthenticated.value = false
    kcUser.value = {}
    accountStore.currentAccount = {}
  })

  it('does nothing without a client id', () => {
    nuxt.runtimeConfig.public.ldClientId = ''
    useConnectLaunchdarklyStore().init()
    expect(initialize).not.toHaveBeenCalled()
  })

  it('starts anonymous when nobody is logged in', () => {
    useConnectLaunchdarklyStore().init()
    expect(initialize).toHaveBeenCalledWith('ld-client', {
      kind: 'multi',
      user: { key: 'anonymous', appSource: 'strr-host-pm-web' },
      org: { key: 'anonymous', appName: 'strr-host-pm-web' }
    }, ldOptions)
  })

  it('identifies the logged-in user and their current account', () => {
    isAuthenticated.value = true
    kcUser.value = {
      keycloakGuid: 'guid-1',
      firstName: 'Pat',
      lastName: 'Lee',
      email: 'pat@example.com',
      roles: ['public_user'],
      loginSource: 'BCSC'
    }
    const account = { accountType: 'PREMIUM', accountStatus: 'ACTIVE', type: 'ACCOUNT', label: 'Pat Co' }
    accountStore.currentAccount = { id: 42, ...account }
    useConnectLaunchdarklyStore().init()
    expect(initialize).toHaveBeenCalledWith('ld-client', {
      kind: 'multi',
      user: {
        key: 'guid-1',
        firstName: 'Pat',
        lastName: 'Lee',
        email: 'pat@example.com',
        roles: ['public_user'],
        loginSource: 'BCSC',
        appSource: 'strr-host-pm-web'
      },
      org: { key: 42, ...account, appSource: 'strr-host-pm-web' }
    }, ldOptions)
  })

  it('stores the flags once the client is ready, and only initializes once', () => {
    const store = useConnectLaunchdarklyStore()
    store.init()
    expect(store.ldInitialized).toBe(false)
    expect(store.getStoredFlag('enable-fee-gst')).toBeUndefined()

    handlers.initialized!()
    expect(store.ldInitialized).toBe(true)
    expect(store.getStoredFlag('enable-fee-gst')).toBe(true)

    store.init()
    expect(initialize).toHaveBeenCalledTimes(1)
  })

  it('reads live flags from the client, or null before init', () => {
    const store = useConnectLaunchdarklyStore()
    expect(store.getFeatureFlag('enable-fee-gst')).toBeNull()
    store.init()
    expect(store.getFeatureFlag('enable-fee-gst')).toBe('live:enable-fee-gst')
  })

  it('$reset forgets the client and flags', () => {
    const store = useConnectLaunchdarklyStore()
    store.init()
    handlers.initialized!()
    store.$reset()
    expect(store.ldInitialized).toBe(false)
    expect(store.ldClient).toBeNull()
    expect(store.ldFlagSet).toEqual({})
  })
})
