import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive, ref } from 'vue'
import { baseEnI18n } from '../mocks/i18n'
import Dashboard from '~/pages/strata-hotel/dashboard/[applicationId].vue'

const registration = ref<any>(undefined)
const mockGetRegistrationToDos = vi.fn()

mockNuxtImport('useRoute', () => () => ({ query: {}, params: { applicationId: '123' }, meta: {} }))
mockNuxtImport('setBreadcrumbs', () => vi.fn())
mockNuxtImport('useLocalePath', () => () => (path: string) => path)
mockNuxtImport('useNuxtApp', original => () => Object.assign(Object.create(original()), {
  $i18n: baseEnI18n.global
}))

mockNuxtImport('useStrrApi', () => () => ({ getRegistrationToDos: mockGetRegistrationToDos }))

const strataStore = reactive({
  application: ref(undefined),
  registration,
  permitDetails: ref(undefined),
  isPaidApplication: ref(false),
  showPermitDetails: ref(false),
  renewalRegId: ref(undefined),
  isRegistrationRenewal: ref(false),
  downloadApplicationReceipt: vi.fn(),
  openDocInNewTab: vi.fn(),
  loadStrata: vi.fn()
})
mockNuxtImport('useStrrStrataStore', () => () => strataStore)
mockNuxtImport('useStrataFeatureFlags', () => () => ({ isSaveDraftEnabled: ref(true) }))

const TodoStub = defineComponent({
  name: 'Todo',
  props: { id: { type: String, default: '' }, subtitle: { type: String, default: '' } },
  setup: props => () => h('div', { id: props.id }, props.subtitle)
})

const mountDashboard = async () => {
  const wrapper = await mountSuspended(Dashboard, {
    global: { plugins: [baseEnI18n], stubs: { Todo: TodoStub } }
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
