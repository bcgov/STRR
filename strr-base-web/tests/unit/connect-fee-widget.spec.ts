import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { computed, ref, watch } from 'vue'
import en from '../../i18n/locales/en-CA'
import ConnectFeeWidget from '../../app/components/connect/fee/Widget.vue'
import ConnectFeeExtraFee from '../../app/components/connect/fee/ExtraFee.vue'

const fees = ref<Record<string, ConnectFeeItem>>({})
const isPlaceholderFeeSet = ref(false)
const feeOptions = ref({
  showFutureEffectiveFees: false,
  showPriorityFees: false,
  showProcessingFees: false,
  showGst: false,
  showPst: false,
  showServiceFees: true
})

const mockFeeItem: ConnectFeeItem = {
  filingTypeCode: 'STRR',
  filingType: 'strr',
  filingFees: 100,
  total: 105,
  futureEffectiveFees: 0,
  priorityFees: 0,
  processingFees: 0,
  serviceFees: 0,
  tax: { gst: 5, pst: 0 }
}

vi.stubGlobal('ref', ref)
vi.stubGlobal('computed', computed)
vi.stubGlobal('watch', watch)
vi.stubGlobal('storeToRefs', (store: Record<string, unknown>) => store)
vi.stubGlobal('useMediaQuery', () => ref(false))
vi.stubGlobal('useNuxtApp', () => ({ $i18n: { t: (key: string) => key } }))
vi.stubGlobal('useConnectFeeStore', () => ({
  feeOptions,
  fees,
  placeholderFeeItem: ref({ ...mockFeeItem, isPlaceholder: true, serviceFees: 1.5, tax: { gst: 0.08, pst: 0 } }),
  isPlaceholderFeeSet,
  total: computed(() => Object.values(fees.value).reduce((sum, fee) => sum + fee.total, 0)),
  totalServiceFees: ref(0),
  totalFutureEffectiveFees: ref(0),
  totalPriorityFees: ref(0),
  totalProcessingFees: ref(0),
  totalPst: ref(0),
  totalGst: computed(() => Object.values(fees.value).reduce((sum, fee) => sum + fee.tax.gst, 0)),
  userSelectedPaymentMethod: ref(undefined),
  allowedPaymentMethods: ref([]),
  userPaymentAccount: ref(undefined),
  allowAlternatePaymentMethod: ref(false)
}))

const mountComponent = () => mount(ConnectFeeWidget, {
  global: {
    mocks: { $t: (key: string) => key },
    components: { ConnectFeeExtraFee },
    stubs: {
      UButton: true,
      UIcon: true,
      USelectMenu: true,
      ConnectTransitionCollapse: { template: '<div><slot /></div>' }
    }
  }
})

describe('ConnectFeeWidget GST line', () => {
  beforeEach(() => {
    fees.value = {}
    feeOptions.value.showGst = true
    isPlaceholderFeeSet.value = false
  })

  it('has an English GST label', () => {
    expect(en.ConnectFeeWidget.feeSummary.gst).toBe('GST')
  })

  it('hides the GST line when showGst is off', () => {
    feeOptions.value.showGst = false
    fees.value = { STRR: mockFeeItem }
    expect(mountComponent().find('[data-testid="fee-gst"]').exists()).toBe(false)
  })

  it('shows the GST amount once fees are loaded', () => {
    fees.value = { STRR: mockFeeItem }
    expect(mountComponent().find('[data-testid="fee-gst"]').text()).toContain('$5.00')
  })

  it('shows no Service Fee or GST amount until the placeholder fees are set', () => {
    const wrapper = mountComponent()
    expect(wrapper.find('[data-testid="fee-service"]').text()).toContain('$ -')
    expect(wrapper.find('[data-testid="fee-gst"]').text()).toContain('$ -')
  })

  it('shows the placeholder Service Fee and GST once they are set', () => {
    isPlaceholderFeeSet.value = true
    const wrapper = mountComponent()
    expect(wrapper.find('[data-testid="fee-service"]').text()).toContain('$1.50')
    expect(wrapper.find('[data-testid="fee-gst"]').text()).toContain('$0.08')
  })
})
