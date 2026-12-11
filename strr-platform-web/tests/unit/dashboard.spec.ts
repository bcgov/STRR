import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { enI18n } from '../mocks/i18n'
import Dashboard from '~/pages/platform/dashboard.vue'

const { handlePaymentRedirect } = vi.hoisted(() => ({ handlePaymentRedirect: vi.fn() }))

mockNuxtImport('useConnectNav', () => () => ({ handlePaymentRedirect }))
mockNuxtImport('useStrrPlatformStore', () => () => ({
  application: ref({
    header: {
      applicationNumber: '12345',
      status: 'PAYMENT_DUE',
      paymentToken: 789,
      hostActions: ['SUBMIT_PAYMENT']
    }
  }),
  registration: ref(),
  permitDetails: ref(),
  showPermitDetails: ref(false),
  loadPlatform: vi.fn()
}))

it('returns to the Platform dashboard after Pay Now on an existing application', async () => {
  const wrapper = await mountSuspended(Dashboard, { global: { plugins: [enI18n] } })
  await flushPromises()
  await wrapper.get('[data-test-id="todo-complete-payment"] button').trigger('click')
  expect(handlePaymentRedirect).toHaveBeenCalledWith(789, '/platform/dashboard')
})
