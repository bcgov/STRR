import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Settings } from 'luxon'
import en from '../../i18n/locales/en-CA'
import { ApplicationStatus } from '~/enums/application-status'
import { ApplicationType } from '~/enums/application-type'
import { daysUntilExpiry } from '~/utils/date'
import { getDaysToExpiryColumn } from '~/utils/accountDashHelpers'

const translate = (key: string, count?: number) =>
  count === undefined ? key : `${(en.label as Record<string, any>)[key.replace('label.', '')]} [${count}]`
vi.stubGlobal('useNuxtApp', () => ({ $i18n: { t: translate } }))
vi.stubGlobal('ApplicationStatus', ApplicationStatus)
vi.stubGlobal('ApplicationType', ApplicationType)

const { getTodoRenewalInfo } = await import('../../app/utils/todoItems')

// As the API sends it: the expiry date at 23:59:59, with no offset. Valid until midnight in Vancouver.
const EXPIRY = '2027-03-05T23:59:59'

describe('days until a registration expires', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => {
    vi.useRealTimers()
    Settings.defaultZone = 'system'
  })

  it.each([
    ['noon, 4 days before', '2027-03-01T19:00:00Z', 4],
    ['6 pm, 4 days before', '2027-03-02T01:00:00Z', 4],
    ['noon on the expiry date', '2027-03-05T19:00:00Z', 0],
    ['6 pm on the expiry date', '2027-03-06T01:00:00Z', 0],
    ['the last second of the expiry date', '2027-03-06T06:59:59Z', 0],
    ['midnight after the expiry date', '2027-03-06T07:00:00Z', -1]
  ])('at %s in Vancouver', (_, now, days) => {
    vi.setSystemTime(new Date(now))

    for (const browserZone of ['America/Vancouver', 'Pacific/Honolulu', 'Asia/Tokyo']) {
      Settings.defaultZone = browserZone
      expect(daysUntilExpiry(EXPIRY)).toBe(days)
    }
    expect(daysUntilExpiry(`${EXPIRY}Z`)).toBe(days)

    // the renewal to-do is overdue only once the expiry date has ended
    const { isOverdue, countdownLabel, renewalDueDate } = getTodoRenewalInfo(EXPIRY)
    expect(isOverdue).toBe(days < 0)
    expect(countdownLabel).toBe(days < 0 ? 'label.renewalOverdue' : translate('label.renewalDayCount', days))
    expect(renewalDueDate).toBe('Mar 5, 2027')

    const header = { registrationEndDate: EXPIRY } as unknown as ApplicationHeader
    expect(getDaysToExpiryColumn(header).value).toBe(days)
  })

  it('counts whole days across the end of standard time in 2026', () => {
    vi.setSystemTime(new Date('2026-03-01T20:00:00Z')) // noon, UTC-8
    expect(daysUntilExpiry('2026-03-20T23:59:59')).toBe(19) // UTC-7
  })
})
