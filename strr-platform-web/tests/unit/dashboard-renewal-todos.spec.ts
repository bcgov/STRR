import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive, ref } from 'vue'
import { enI18n } from '../mocks/i18n'
import Dashboard from '~/pages/platform/dashboard.vue'

const registration = ref<any>(undefined)
const mockGetRegistrationToDos = vi.fn()

mockNuxtImport('useRoute', () => () => ({ query: {}, params: {}, meta: {} }))
mockNuxtImport('setBreadcrumbs', () => vi.fn())
mockNuxtImport('useLocalePath', () => () => (path: string) => path)
mockNuxtImport('useNuxtApp', original => () => Object.assign(Object.create(original()), {
  $i18n: enI18n.global
}))

mockNuxtImport('useStrrApi', () => () => ({ getRegistrationToDos: mockGetRegistrationToDos }))

const platformStore = reactive({
  application: ref(undefined),
  registration,
  permitDetails: ref(undefined),
  isPaidApplication: ref(false),
  showPermitDetails: ref(false),
  renewalRegId: ref(undefined),
  isRegistrationRenewal: ref(false),
  downloadApplicationReceipt: vi.fn(),
  loadPlatform: vi.fn()
})
mockNuxtImport('useStrrPlatformStore', () => () => platformStore)
mockNuxtImport('useConnectLaunchdarklyStore', () => () => ({
  getStoredFlag: (name: string) => name === 'enable-save-draft'
}))

const TodoStub = defineComponent({
  name: 'Todo',
  props: { id: { type: String, default: '' }, subtitle: { type: String, default: '' } },
  setup: props => () => h('div', { id: props.id }, props.subtitle)
})

const mountDashboard = async () => {
  const wrapper = await mountSuspended(Dashboard, {
    global: { plugins: [enI18n], stubs: { Todo: TodoStub } }
  })
  await flushPromises()
  return wrapper
}

describe('Renewal todos on the dashboard', () => {
  beforeEach(() => {
    registration.value = { id: 7, status: 'ACTIVE', expiryDate: '2027-02-24T23:59:59' }
  })

  it('skips draft and payment todos that have no application number', async () => {
    mockGetRegistrationToDos.mockResolvedValue({
      todos: [
        { task: { type: 'REGISTRATION_RENEWAL_DRAFT' } },
        { task: { type: 'REGISTRATION_RENEWAL_PAYMENT_PENDING' } }
      ]
    })
    const wrapper = await mountDashboard()

    expect(mockGetRegistrationToDos).toHaveBeenCalledWith(7)
    expect(wrapper.findComponent(TodoStub).exists()).toBe(false)
  })
})
