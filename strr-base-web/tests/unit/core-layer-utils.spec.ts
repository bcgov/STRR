import { createPinia, defineStore, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { importLayerFile, stubNuxt } from './helpers/layer'

const nuxt = stubNuxt()
const logFetchError = vi.fn()
vi.stubGlobal('logFetchError', logFetchError)

const { appendUrlParam } = await importLayerFile('utils/appendUrlParam.ts')
const { parseSpecialChars } = await importLayerFile('utils/parseSpecialChars.ts')
const { setBreadcrumbs } = await importLayerFile('utils/setBreadcrumbs.ts')
const { setOnBeforeSessionExpired } = await importLayerFile('utils/setOnBeforeSessionExpired.ts')
const { resetPiniaStores } = await importLayerFile('utils/resetPiniaStores.ts')

describe('core layer utils', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    nuxt.route.meta = {}
    nuxt.runtimeConfig.public = { environment: '' }
  })

  it('appendUrlParam adds a query param with the right separator', () => {
    expect(appendUrlParam('https://x/page', 'accountid', 12)).toBe('https://x/page?accountid=12')
    expect(appendUrlParam('https://x/page?a=1', 'b', 'two')).toBe('https://x/page?a=1&b=two')
  })

  it.each([
    [undefined, 'N/A'],
    ['', 'N/A'],
    ['Plain text 123', 'Plain text 123'],
    ['Café Montréal', 'Café Montréal'],
    ['Smith &amp; Sons', 'Smith & Sons'],
    ['&lt;b&gt;bold&lt;/b&gt;', '<b>bold</b>']
  ])('parseSpecialChars(%s) is %s', (text, expected) => {
    expect(parseSpecialChars(text)).toBe(expected)
  })

  it('parseSpecialChars uses the given fallback', () => {
    expect(parseSpecialChars(null, '-')).toBe('-')
  })

  it('setBreadcrumbs puts the breadcrumbs on the current route', () => {
    const breadcrumbs = [{ label: 'Dashboard', to: '/dashboard' }]
    setBreadcrumbs(breadcrumbs)
    expect(nuxt.route.meta.breadcrumbs).toBe(breadcrumbs)
  })

  describe('setOnBeforeSessionExpired', () => {
    it('sets a route callback that awaits the given one', async () => {
      let saved = false
      setOnBeforeSessionExpired(() => Promise.resolve().then(() => { saved = true }))
      await nuxt.route.meta.onBeforeSessionExpired()
      expect(saved).toBe(true)
    })

    it('logs an error from the given callback instead of throwing', async () => {
      const error = new Error('save failed')
      setOnBeforeSessionExpired(() => Promise.reject(error))
      await expect(nuxt.route.meta.onBeforeSessionExpired()).resolves.toBeUndefined()
      expect(logFetchError).toHaveBeenCalledWith(error, 'Error during session expiration handling')
    })
  })

  describe('resetPiniaStores', () => {
    const useCounter = (id: string) => defineStore(id, { state: () => ({ count: 0 }) })()
    const useSetupStore = defineStore('setup-store', () => ({ count: ref(0) }))

    beforeEach(() => {
      setActivePinia(createPinia())
    })

    it('resets every store when no ids are given', () => {
      const a = useCounter('a')
      const b = useCounter('b')
      a.count = 1
      b.count = 2
      resetPiniaStores()
      expect([a.count, b.count]).toEqual([0, 0])
    })

    it('resets only the given stores', () => {
      const a = useCounter('a')
      const b = useCounter('b')
      a.count = 1
      b.count = 2
      resetPiniaStores(['b'])
      expect([a.count, b.count]).toEqual([1, 0])
    })

    it('skips stores without $reset, warning only in Development', () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
      useSetupStore().count = 3
      resetPiniaStores()
      expect(warn).not.toHaveBeenCalled()

      nuxt.runtimeConfig.public.environment = 'Development'
      resetPiniaStores()
      expect(warn).toHaveBeenCalledWith('Store "setup-store" does not implement $reset. Skipping reset.')
      expect(useSetupStore().count).toBe(3)
    })
  })
})
