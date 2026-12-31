import { mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { ref, reactive, nextTick } from 'vue'
import {
  mockApplications,
  mockHostApplicationWithReviewer,
  mockHostApplicationWithoutReviewer,
  mockHostRegistration,
  mockProvisionalReviewApplication
} from '../mocks/mockedData'
import { enI18n } from '../mocks/i18n'
import Dashboard from '~/pages/dashboard.vue'
import {
  ApplicationStatus,
  ApplicationType,
  RegistrationStatus,
  PrExemptionReason,
  StrataHotelCategory
} from '#imports'

const mockedResp: ApiApplicationsListResp = {
  applications: mockApplications,
  total: mockApplications.length,
  limit: 50,
  page: 1
}

// Create a mock store with reactive filters
const createMockStore = (initialFilters = {}) => {
  const tableFilters = reactive({
    searchText: '',
    registrationNumber: '',
    registrationType: [] as ApplicationType[],
    requirements: [],
    applicantName: '',
    propertyAddress: '',
    status: [],
    subStatus: [],
    submissionDate: { start: null, end: null },
    lastModified: { start: null, end: null },
    localGov: '',
    adjudicator: '',
    hasEmailFailure: false,
    ...initialFilters
  })

  const applicationsOnlyStatuses = [
    ApplicationStatus.FULL_REVIEW
  ]
  const registrationsOnlyStatuses = ['ACTIVE']

  return {
    tableFilters,
    tableLimit: ref(10),
    tablePage: ref(1),
    applicationsOnlyStatuses,
    registrationsOnlyStatuses,
    fetchApplications: vi.fn().mockResolvedValue(mockedResp),
    fetchRegistrations: vi.fn().mockResolvedValue({ registrations: [], total: 0 }),
    approveApplication: vi.fn(),
    rejectApplication: vi.fn(),
    getNextApplication: vi.fn().mockResolvedValue(mockApplications[0]),
    getApplicationById: vi.fn().mockResolvedValue(mockApplications[0]),
    getDocument: vi.fn(),
    openDocInNewTab: vi.fn(),
    resetFilters: vi.fn(() => {
      Object.assign(tableFilters, {
        searchText: '',
        registrationNumber: '',
        registrationType: [] as ApplicationType[],
        requirements: [],
        applicantName: '',
        propertyAddress: '',
        status: [],
        subStatus: [],
        submissionDate: { start: null, end: null },
        lastModified: { start: null, end: null },
        localGov: '',
        adjudicator: '',
        hasEmailFailure: false
      })
    }),
    assignApplication: vi.fn()
  }
}

let mockStore: ReturnType<typeof createMockStore>

vi.mock('@/stores/examiner', () => ({
  useExaminerStore: () => mockStore
}))

const defaultAsyncData = () => ({
  data: {
    applications: mockApplications,
    total: mockApplications.length
  },
  status: ref('idle'),
  refresh: vi.fn()
})

vi.stubGlobal('useAsyncData', defaultAsyncData)
vi.stubGlobal('useLazyAsyncData', defaultAsyncData)

const { mockUseExaminerFeatureFlags } = vi.hoisted(() => ({
  mockUseExaminerFeatureFlags: vi.fn()
}))

vi.mock('@/composables/useExaminerFeatureFlags', () => ({
  useExaminerFeatureFlags: mockUseExaminerFeatureFlags
}))

// Filter Persistence tests assert tab/store behavior without persistence side effects
vi.mock('@/composables/useExaminerDashboardPersistence', () => ({
  useExaminerDashboardPersistence: vi.fn(() => ({
    hasSavedAppState: vi.fn(() => false),
    hasSavedRegState: vi.fn(() => false)
  })),
  loadSavedTab: vi.fn(() => null)
}))

describe('Examiner Dashboard Page', () => {
  let wrapper: any

  beforeEach(async () => {
    mockUseExaminerFeatureFlags.mockReturnValue({
      isSplitDashboardTableEnabled: ref(true),
      isNewDocumentIndicatorEnabled: ref(true)
    })
    mockStore = createMockStore()
    wrapper = await mountSuspended(Dashboard, {
      global: { plugins: [enI18n] }
    })

    await nextTick()
  })

  // a page left mounted would keep its rows for the next one, which uses the same data key
  afterEach(() => { wrapper.unmount() })

  it('should produce correct Host PR Requirements', () => {
    expect(wrapper.exists()).toBe(true)
    const getPrReq = (reg: ApiHostApplication) => wrapper.vm.getHostPrRequirements(reg)

    const prRequirements = getPrReq(mockApplications[0]?.registration)
    expect(prRequirements).toBe('PR, BL')

    const prRequirements2 = getPrReq({
      ...mockApplications[0]?.registration,
      strRequirements: {
        isBusinessLicenceRequired: true,
        isPrincipalResidenceRequired: false,
        isStrProhibited: true,
        isStraaExempt: null,
        organizationNm: ''
      }
    })

    expect(prRequirements2).not.toContain('Prohibited') // Prohibited was excluded in 1187
    expect(prRequirements2).toBe('BL')

    const prRequirements3 = getPrReq({
      ...mockApplications[0]?.registration,
      unitDetails: {
        ...mockApplications[0]?.registration.unitDetails,
        prExemptReason: PrExemptionReason.FARM_LAND
      },
      strRequirements: {
        isBusinessLicenceRequired: true,
        isPrincipalResidenceRequired: false,
        isStrProhibited: true,
        isStraaExempt: null,
        organizationNm: ''
      }
    })

    expect(prRequirements3).not.toContain('Prohibited') // Prohibited was excluded in 1187
    expect(prRequirements3).toBe('PR-ex-farm, BL')
  })

  it('renders the Dashboard page and applications table', () => {
    expect(wrapper.findTestId('examiner-dashboard-page').exists()).toBe(true)
    expect(wrapper.findTestId('applications-table').exists()).toBe(true)
    expect(wrapper.findTestId('applications-pagination').exists()).toBe(mockApplications.length > 50)

    const { applications } = wrapper.vm.applicationOrRegistrationList
    expect(applications.length).toBe(mockApplications.length)
    expect(applications[0].applicantName).toEqual(
      displayContactFullName(mockApplications[0]?.registration.primaryContact)
    )

    const applicationText = wrapper.findTestId('applications-table').text()
    const { header, registration } = mockApplications[0] as ApiApplicationBaseResp
    expect(applicationText).toContain(header.applicationNumber)
    expect(applicationText).toContain(header.hostStatus)
    expect(applicationText).toContain(displayContactFullName(registration.primaryContact))
    expect(applicationText).toContain(registration.unitAddress.city)
  })

  it('binds table loading state to query status', () => {
    const table = wrapper.findComponent({ name: 'UTable' })
    expect(table.exists()).toBe(true)
    expect(table.props('loading')).toBe(false)
  })

  it('renders the assignee column correctly', () => {
    expect(wrapper.findTestId('applications-table').exists()).toBe(true)
    const { applications } = wrapper.vm.applicationOrRegistrationList
    const appWithReviewer = applications.find(app =>
      app.adjudicator === mockHostApplicationWithReviewer.header.assignee?.username
    )
    expect(appWithReviewer).toBeDefined()
    expect(appWithReviewer?.adjudicator).toBe(mockHostApplicationWithReviewer.header.assignee?.username)
    const appWithoutReviewer = applications.find(app =>
      app.applicationNumber === mockHostApplicationWithoutReviewer.header.applicationNumber
    )
    expect(appWithoutReviewer).toBeDefined()
    expect(appWithoutReviewer?.adjudicator).toBe('-')
    const applicationText = wrapper.findTestId('applications-table').text()
    expect(applicationText).toContain(mockHostApplicationWithReviewer.header.assignee?.username)
  })

  it('renders split dashboard with applications and registrations tabs', () => {
    // make sure feature flag is enabled
    expect(wrapper.vm.isSplitDashboardTableEnabled).toBe(true)

    const tabs = wrapper.findTestId('application-and-registrations-tabs')
    expect(tabs.exists()).toBe(true)

    // verify the columns include the alternate labels for split dashboard
    const columns = wrapper.vm.columns
    const registrationNumberColumn = columns.find((col: any) => col.key === 'registrationNumber')
    expect(registrationNumberColumn).toBeDefined()
    expect(registrationNumberColumn.label).toBe('Application #') // this is when isApplicationTab is true

    // Verify 'status' column appears before 'registrationType' (different order in split view)
    const statusIndex = columns.findIndex((col: any) => col.key === 'status')
    const regTypeIndex = columns.findIndex((col: any) => col.key === 'registrationType')
    expect(statusIndex).toBeLessThan(regTypeIndex)

    // verify 'localGov' column (only in split dashboard view)
    const localGovColumn = columns.find((col: any) => col.key === 'localGov')
    expect(localGovColumn).toBeDefined()

    // verify 'submissionDate' column does not exist (not in split dashboard view)
    const submissionDateColumn = columns.find((col: any) => col.key === 'submissionDate')
    expect(submissionDateColumn).toBeUndefined()
  })

  it('shows the time last modified for an application, but not for a registration', async () => {
    mockUseExaminerFeatureFlags.mockReturnValue({
      isSplitDashboardTableEnabled: ref(false), // only this view has the column
      isNewDocumentIndicatorEnabled: ref(true)
    })
    // the API sends null until there's a decision
    const { header, ...rest } = mockHostApplicationWithoutReviewer
    const application = { ...rest, header: { ...header, decisionDate: null } }
    mockStore = createMockStore()
    mockStore.fetchApplications.mockResolvedValue({
      applications: [application, mockProvisionalReviewApplication],
      total: 2
    })
    wrapper.unmount()
    clearNuxtData()
    wrapper = await mountSuspended(Dashboard, { global: { plugins: [enI18n] } })
    await flushPromises()

    const column = wrapper.vm.columnsTable.findIndex((col: any) => col.key === 'lastModified')
    const [applicationText, registrationText] = wrapper.findTestId('applications-table').findAll('tbody tr')
      .map((row: any) => row.findAll('td')[column].text())
    expect(applicationText).toMatch(/^\d{4}-\d{2}-\d{2}\s*\d{1,2}:\d{2}\s[ap]m$/)
    expect(registrationText).toBe('2025-08-20')
  })

  describe('Filter Persistence', () => {
    it('should set default status filters when on applications tab with split dashboard enabled', async () => {
      mockStore = createMockStore()
      await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      // Verify that status filters are set to applicationsOnlyStatuses
      expect(mockStore.tableFilters.status).toEqual(mockStore.applicationsOnlyStatuses)
    })

    it('should preserve filters when navigating back from detail page', async () => {
      // Set up initial filters
      const initialFilters = {
        registrationType: ['HOST'],
        requirements: ['PR'],
        searchText: 'test search'
      }
      mockStore = createMockStore(initialFilters)

      await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      // Simulate navigating back - component remounts
      // Filters should still be preserved
      expect(mockStore.tableFilters.registrationType).toEqual(['HOST'])
      expect(mockStore.tableFilters.requirements).toEqual(['PR'])
      expect(mockStore.tableFilters.searchText).toBe('test search')
    })

    it('should NOT reset filters when feature flag changes but tab is still applications', async () => {
      const initialFilters = {
        registrationType: ['HOST'],
        requirements: ['PR']
      }
      mockStore = createMockStore(initialFilters)

      const wrapper = await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      // Store initial filter values
      const initialRegType = [...mockStore.tableFilters.registrationType]
      const initialRequirements = [...mockStore.tableFilters.requirements]

      // Simulate feature flag change (but still on applications tab)
      // The watcher should NOT reset filters
      wrapper.vm.isApplicationTab = true
      await nextTick()

      // Filters should still be preserved
      expect(mockStore.tableFilters.registrationType).toEqual(initialRegType)
      expect(mockStore.tableFilters.requirements).toEqual(initialRequirements)
    })

    it('should set status filters only when both isApplicationTab and isSplitDashboardTableEnabled true', async () => {
      mockStore = createMockStore({ status: [] })

      const wrapper = await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      // When on applications tab with split dashboard enabled, status should be set
      expect(wrapper.vm.isApplicationTab).toBe(true)
      expect(wrapper.vm.isSplitDashboardTableEnabled).toBe(true)
      expect(mockStore.tableFilters.status).toEqual(mockStore.applicationsOnlyStatuses)
    })

    it('should preserve custom status filters when on applications tab (do not overwrite with default)', async () => {
      const customStatusFilters = [ApplicationStatus.FULL_REVIEW, ApplicationStatus.PAID]
      mockStore = createMockStore({ status: customStatusFilters })

      await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      // User's status selection is preserved (when returning from application detail)
      expect(mockStore.tableFilters.status).toEqual(customStatusFilters)
    })

    it('should NOT call resetFilters when switching to registrations tab (each tab has its own state)', async () => {
      const initialFilters = {
        registrationType: ['HOST'],
        requirements: ['PR'],
        searchText: 'test'
      }
      mockStore = createMockStore(initialFilters)

      const wrapper = await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      const tabLinks = wrapper.vm.tabLinks
      const registrationsTab = tabLinks.find((tab: any) => !tab.active)

      registrationsTab.click()
      await nextTick()

      // With persistence, we load the registrations tab state instead of resetting
      expect(mockStore.resetFilters).not.toHaveBeenCalled()
    })

    it('should preserve filters when switching to registrations tab and back (with persistence mocked)', async () => {
      const initialFilters = {
        registrationType: ['HOST'],
        requirements: ['PR']
      }
      mockStore = createMockStore(initialFilters)

      const wrapper = await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      await nextTick()

      const initialRegType = [...mockStore.tableFilters.registrationType]
      const initialRequirements = [...mockStore.tableFilters.requirements]

      wrapper.vm.isApplicationTab = false
      await nextTick()

      wrapper.vm.isApplicationTab = true
      await nextTick()

      // With persistence mocked, store is not overwritten; filters remain
      expect(mockStore.tableFilters.registrationType).toEqual(initialRegType)
      expect(mockStore.tableFilters.requirements).toEqual(initialRequirements)
    })
  })

  describe('getConditionsColumnForRegistration - Registration Requirements Display', () => {
    it('should display PR and BL when strRequirements is provided', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: true,
          isBusinessLicenceRequired: true,
          isStrProhibited: false,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prRequired: null,
          blRequired: null
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toContain('PR')
      expect(result).toContain('BL')
    })

    it('should fall back to unitDetails when strRequirements is missing', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: undefined,
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prRequired: true,
          blRequired: true
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toContain('PR')
      expect(result).toContain('BL')
    })

    it('should prefer strRequirements over unitDetails when both are present', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: true,
          isBusinessLicenceRequired: false,
          isStrProhibited: false,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prRequired: false,
          blRequired: true // This should be ignored
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toContain('PR')
      expect(result).not.toContain('BL')
    })

    it('should not display "Prohibited" when isStrProhibited is true in strRequirements', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: false,
          isBusinessLicenceRequired: false,
          isStrProhibited: true,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).not.toContain('Prohibited')
    })

    it('should display PR exempt reason from unitDetails', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: true,
          isBusinessLicenceRequired: false,
          isStrProhibited: false,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prExemptReason: PrExemptionReason.FARM_LAND
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toContain('PR-ex-farm')
    })

    it('should display strata hotel category from unitDetails', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: false,
          isBusinessLicenceRequired: false,
          isStrProhibited: false,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          strataHotelCategory: StrataHotelCategory.MULTI_UNIT_NON_PR
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toContain('Category 2')
    })

    it('should display "None" when no requirements are present', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: false,
          isBusinessLicenceRequired: false,
          isStrProhibited: false,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prRequired: false,
          blRequired: false,
          prExemptReason: undefined,
          strataHotelCategory: undefined
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      // The translation key 'page.dashboardList.requirements.host.none' should return "None"
      expect(result).toBe('None')
    })

    it('should handle null values in strRequirements gracefully', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: null as any,
          isBusinessLicenceRequired: null as any,
          isStrProhibited: false,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prRequired: true,
          blRequired: true
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      // Should fall back to unitDetails when strRequirements values are null
      expect(result).toContain('PR')
      expect(result).toContain('BL')
    })

    it('should combine multiple requirements correctly', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: {
          isPrincipalResidenceRequired: true,
          isBusinessLicenceRequired: true,
          isStrProhibited: true,
          isStraaExempt: false,
          organizationNm: 'City of Vancouver'
        },
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prExemptReason: PrExemptionReason.FRACTIONAL_OWNERSHIP
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toContain('PR')
      expect(result).toContain('BL')
      expect(result).not.toContain('Prohibited')
      expect(result).toContain('PR-ex-fractional')
    })

    it('should handle missing strRequirements and null unitDetails', () => {
      const registration: HostRegistrationResp = {
        ...mockHostRegistration,
        strRequirements: undefined,
        unitDetails: {
          ...mockHostRegistration.unitDetails,
          prRequired: null,
          blRequired: null,
          prExemptReason: undefined,
          strataHotelCategory: undefined
        }
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      // Should return "None" when no requirements are found
      expect(result).toBe('None')
    })

    it('should display "-" for STRATA_HOTEL registration type', () => {
      const registration = {
        ...mockHostRegistration,
        registrationType: ApplicationType.STRATA_HOTEL
      }

      const result = wrapper.vm.getConditionsColumnForRegistration(registration)
      expect(result).toBe('-')
    })
  })

  describe('shouldShowRenewalBadge', () => {
    const headerBase = {
      ...mockHostRegistration.header,
      decider: {} as { username?: string },
      applications: [] as { applicationType?: string, applicationStatus?: ApplicationStatus }[]
    }

    it('returns false when there are no applications', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...headerBase,
          applications: []
        }
      }
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(false)
    })

    it('returns false when there is no renewal application', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...headerBase,
          applications: [
            {
              applicationType: 'host',
              applicationStatus: ApplicationStatus.FULL_REVIEW
            }
          ]
        }
      }
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(false)
    })

    it.each([
      { status: ApplicationStatus.FULL_REVIEW, label: 'full review' },
      { status: ApplicationStatus.FULL_REVIEW_APPROVED, label: 'full review approved' },
      { status: ApplicationStatus.AUTO_APPROVED, label: 'auto approved' },
      { status: undefined, label: 'missing status' }
    ])('returns false when latest status is not provisional review queue status ($label)', ({ status }) => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...headerBase,
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: status
            }
          ]
        }
      }
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(false)
    })

    it.each([
      { decisionDateTime: '2026-06-02T00:00:00+00:00', when: 'after', expected: false },
      { decisionDateTime: '2026-05-31T00:00:00+00:00', when: 'before', expected: true }
    ])('returns $expected when the registration was decided $when the renewal was submitted',
      ({ decisionDateTime, expected }) => {
        const reg = {
          ...mockHostRegistration,
          header: {
            ...headerBase,
            decider: { username: 'examiner' },
            decisionDateTime,
            applications: [
              {
                applicationType: 'renewal',
                applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED,
                submittedDateTime: '2026-06-01T00:00:00+00:00'
              }
            ]
          }
        }
        expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(expected)
      })

    it('returns false when latest renewal application has a decider', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...headerBase,
          decider: {},
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED,
              decider: { username: 'examiner' }
            }
          ]
        }
      }
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(false)
    })

    it('returns true when it matches Review Renew predicate', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...headerBase,
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED
            }
          ]
        }
      }
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(true)
    })

    it('returns true when an older renewal exists and latest provisional application is registration', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...headerBase,
          applications: [
            {
              applicationType: 'registration',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED
            },
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED
            }
          ]
        }
      }
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(true)
    })
  })

  describe('getRegistrationSubStatus', () => {
    it('shows Review for provisional status when there is no examiner review', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          assignee: {},
          decider: {},
          applications: [
            {
              applicationType: 'registration',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Review')
    })

    it('shows Review for provisional status when only assignee exists', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          assignee: { username: 'examiner1' },
          decider: {},
          applications: [
            {
              applicationType: 'registration',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED,
              assignee: { username: 'examiner1' },
              decider: {}
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Review')
    })

    it('shows Approved for provisional status when an examiner reviewed the file', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          decider: { username: 'examiner1' },
          applications: [
            {
              applicationType: 'registration',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Approved')
    })

    it('shows Cancelled when registration is cancelled, even if latest application is review', () => {
      const reg = {
        ...mockHostRegistration,
        status: RegistrationStatus.CANCELLED,
        header: {
          ...mockHostRegistration.header,
          applications: [
            {
              applicationType: 'registration',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Cancelled')
    })

    it('shows Suspended when registration is suspended, even if renewal review exists', () => {
      const reg = {
        ...mockHostRegistration,
        status: RegistrationStatus.SUSPENDED,
        header: {
          ...mockHostRegistration.header,
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.FULL_REVIEW
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Suspended')
    })

    // A registration-level decision only counts as the renewal's review if it was made on or after the latest
    // renewal awaiting review was submitted
    it.each([
      { decisionDateTime: '2026-06-02T00:00:00+00:00', expected: 'Approved' },
      { decisionDateTime: '2026-06-01T00:00:00+00:00', expected: 'Approved' },
      { decisionDateTime: '2026-05-31T00:00:00+00:00', expected: 'Review Renew' },
      { decisionDateTime: null, expected: 'Review Renew' }
    ])('shows $expected when the registration was decided at $decisionDateTime', ({ decisionDateTime, expected }) => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          decider: { username: 'examiner1' },
          decisionDateTime,
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED,
              applicationDateTime: '2026-05-01T00:00:00+00:00',
              submittedDateTime: '2026-06-01T00:00:00+00:00',
              decider: {}
            },
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.PROVISIONAL_REVIEW,
              applicationDateTime: '2025-05-01T00:00:00+00:00',
              submittedDateTime: '2025-05-01T00:00:00+00:00',
              decider: {}
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe(expected)
    })

    // An NOC on the registration or on its latest application puts it in the NOC queue, not Review Renew
    it.each([
      {
        nocStatus: RegistrationNocStatus.NOC_PENDING,
        renewalStatus: ApplicationStatus.PROVISIONAL_REVIEW,
        expected: 'NOC - Pending'
      },
      {
        nocStatus: undefined,
        renewalStatus: ApplicationStatus.PROVISIONAL_REVIEW_NOC_PENDING,
        expected: 'NOC - Pending'
      },
      {
        nocStatus: undefined,
        renewalStatus: ApplicationStatus.PROVISIONAL_REVIEW_NOC_EXPIRED,
        expected: 'NOC - Expired'
      },
      // an older renewal still awaiting review doesn't keep it in Review Renew
      {
        nocStatus: undefined,
        renewalStatus: ApplicationStatus.PROVISIONAL_REVIEW_NOC_PENDING,
        expected: 'NOC - Pending',
        olderRenewalStatus: ApplicationStatus.PROVISIONAL_REVIEW
      },
      {
        nocStatus: undefined,
        renewalStatus: ApplicationStatus.PROVISIONAL_REVIEW_NOC_EXPIRED,
        expected: 'NOC - Expired',
        olderRenewalStatus: ApplicationStatus.PROVISIONAL_REVIEW
      }
    ])('shows $expected for a $nocStatus registration with a $renewalStatus renewal (older: $olderRenewalStatus)', (
      { nocStatus, renewalStatus, expected, olderRenewalStatus }
    ) => {
      const reg = {
        ...mockHostRegistration,
        nocStatus,
        header: {
          ...mockHostRegistration.header,
          decider: {},
          applications: [
            { applicationType: 'renewal', applicationStatus: renewalStatus, decider: {} },
            ...(olderRenewalStatus
              ? [{ applicationType: 'renewal', applicationStatus: olderRenewalStatus, decider: {} }]
              : [])
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe(expected)
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(false)
    })

    it('shows Approved instead of Review Renew when latest renewal application has a decider', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          decider: {},
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.PROVISIONALLY_APPROVED,
              decider: { username: 'examiner1' }
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Approved')
    })

    // Newest application first, as the API sends them
    it.each([
      { renewalStatus: ApplicationStatus.DRAFT, decider: {}, expected: 'Review' },
      { renewalStatus: ApplicationStatus.PAYMENT_DUE, decider: {}, expected: 'Review' },
      { renewalStatus: ApplicationStatus.DRAFT, decider: { username: 'examiner1' }, expected: 'Approved' }
    ])('shows $expected when a newer renewal is $renewalStatus', ({ renewalStatus, decider, expected }) => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          decider,
          applications: [
            { applicationType: 'renewal', applicationStatus: renewalStatus, decider: {} },
            { applicationType: 'registration', applicationStatus: ApplicationStatus.PROVISIONAL_REVIEW, decider: {} }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe(expected)
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(false)
    })

    it.each([
      { newer: ApplicationStatus.DRAFT, decider: {} },
      { newer: ApplicationStatus.PAYMENT_DUE, decider: {} },
      { newer: ApplicationStatus.AUTO_APPROVED, decider: {} },
      { newer: ApplicationStatus.PROVISIONALLY_APPROVED, decider: { username: 'examiner1' } }
    ])('shows Review Renew when an older renewal awaits review under a newer $newer renewal', ({ newer, decider }) => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          decider: {},
          applications: [
            { applicationType: 'renewal', applicationStatus: newer, decider },
            { applicationType: 'renewal', applicationStatus: ApplicationStatus.PROVISIONAL_REVIEW, decider: {} }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Review Renew')
      expect(wrapper.vm.shouldShowRenewalBadge(reg)).toBe(true)
    })

    it('does not show Review Renew when latest status is not provisional queue status', () => {
      const reg = {
        ...mockHostRegistration,
        header: {
          ...mockHostRegistration.header,
          decider: {},
          applications: [
            {
              applicationType: 'renewal',
              applicationStatus: ApplicationStatus.FULL_REVIEW_APPROVED
            }
          ]
        }
      }

      expect(wrapper.vm.getRegistrationSubStatus(reg)).toBe('Approved')
    })
  })

  describe('applicationStatusOptions', () => {
    const hasValue = (options: any[], value: any) =>
      options.some((o: any) => o.value === value)

    it('uses splitDashboardApplicationStatusFilters when flag is enabled', () => {
      // default beforeEach already sets flag to true and mounts
      const statusOptions = wrapper.vm.applicationStatusOptions
      expect(hasValue(statusOptions, 'OPEN')).toBe(true)
      expect(hasValue(statusOptions, 'NOT_SUBMITTED')).toBe(true)
      expect(hasValue(statusOptions, ApplicationStatus.PROVISIONAL)).toBe(false)
      expect(hasValue(statusOptions, ApplicationStatus.PAID)).toBe(false)
    })

    it('uses legacyApplicationStatusFilters when flag is disabled', async () => {
      mockUseExaminerFeatureFlags.mockReturnValue({
        isSplitDashboardTableEnabled: ref(false),
        isNewDocumentIndicatorEnabled: ref(true)
      })
      wrapper = await mountSuspended(Dashboard, {
        global: { plugins: [enI18n] }
      })
      const statusOptions = wrapper.vm.applicationStatusOptions
      expect(hasValue(statusOptions, ApplicationStatus.PROVISIONAL)).toBe(true)
      expect(hasValue(statusOptions, ApplicationStatus.PAID)).toBe(true)
      expect(hasValue(statusOptions, 'OPEN')).toBe(false)
      expect(hasValue(statusOptions, 'NOT_SUBMITTED')).toBe(false)
    })

    it('includes alerts column and toggles hasEmailFailure when delivery failures option is selected', async () => {
      const alertsCol = wrapper.vm.columns.find((col: any) => col.key === 'alerts')
      expect(alertsCol).toBeDefined()
      expect(alertsCol.label).toBe('Alerts')
      expect(mockStore.tableFilters.hasEmailFailure).toBe(false)

      wrapper.vm.selectedAlertFilters = ['EMAIL_FAILURE']
      await nextTick()
      expect(mockStore.tableFilters.hasEmailFailure).toBe(true)

      wrapper.vm.selectedAlertFilters = []
      await nextTick()
      expect(mockStore.tableFilters.hasEmailFailure).toBe(false)
    })
  })
})
