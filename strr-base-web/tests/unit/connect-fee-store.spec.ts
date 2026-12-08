import { describe, it, expect, beforeEach, vi } from 'vitest'
import { setActivePinia, createPinia, defineStore } from 'pinia'
import { computed, nextTick, ref, watch } from 'vue'
import { ConnectPayCfsStatus } from '../../app/enums/connect-pay-cfs-status'

const feeGstFlag = ref(false)

vi.stubGlobal('defineStore', defineStore)
vi.stubGlobal('ref', ref)
vi.stubGlobal('computed', computed)
vi.stubGlobal('watch', watch)
vi.stubGlobal('ConnectPayCfsStatus', ConnectPayCfsStatus)
vi.stubGlobal('useNuxtApp', () => ({ $payApi: vi.fn(), $i18n: { t: (key: string) => key } }))
vi.stubGlobal('useFeatureFlags', () => ({
  isFeatureEnabled: (name: string) => computed(() => name === 'enable-fee-gst' && feeGstFlag.value)
}))

const { useConnectFeeStore } = await import('../../app/stores/connectFee')

describe('useConnectFeeStore GST option', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    feeGstFlag.value = false
  })

  it('hides GST when enable-fee-gst is off', () => {
    expect(useConnectFeeStore().feeOptions.showGst).toBe(false)
  })

  it('shows GST when enable-fee-gst is on', () => {
    feeGstFlag.value = true
    expect(useConnectFeeStore().feeOptions.showGst).toBe(true)
  })

  it('follows enable-fee-gst when it changes', async () => {
    const store = useConnectFeeStore()
    feeGstFlag.value = true
    await nextTick()
    expect(store.feeOptions.showGst).toBe(true)
    feeGstFlag.value = false
    await nextTick()
    expect(store.feeOptions.showGst).toBe(false)
  })
})

describe('useConnectFeeStore placeholder GST', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('marks the placeholder fees as set when the service fee is set', () => {
    const store = useConnectFeeStore()
    expect(store.isPlaceholderFeeSet).toBe(false)
    store.setPlaceholderServiceFee(1.5)
    expect(store.isPlaceholderFeeSet).toBe(true)
  })

  it('clears the fees, placeholder fees and fee info on reset', () => {
    const store = useConnectFeeStore()
    store.addReplaceFee({ filingTypeCode: 'TEST' } as ConnectFeeItem)
    store.setPlaceholderServiceFee(1.5)
    store.setPlaceholderGst(0.08)
    store.setFeeInfo('FEE_INFO_1' as FeeInfo)
    store.$resetFees()
    expect(store.fees).toEqual({})
    expect(store.placeholderFeeItem.serviceFees).toBe(0)
    expect(store.placeholderFeeItem.tax.gst).toBe(0)
    expect(store.isPlaceholderFeeSet).toBe(false)
    expect(store.feeInfo).toBeUndefined()
  })

  it('sets the placeholder GST', () => {
    const store = useConnectFeeStore()
    store.setPlaceholderGst(0.08)
    expect(store.placeholderFeeItem.tax.gst).toBe(0.08)
  })
})
