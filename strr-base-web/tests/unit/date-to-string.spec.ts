import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { dateToString, dateToStringPacific } from '~/utils/date'

vi.stubGlobal('useNuxtApp', () => ({ $i18n: { locale: { value: 'en-CA' } } }))

// The API sends UTC, with an offset for some dates and without one for others: both must show the same.
describe('dates from the API shown in Vancouver time', () => {
  // CI runs in UTC, which would hide a date that's read as browser time instead of UTC: read them as Vancouver does
  beforeAll(() => {
    vi.stubGlobal('Date', class extends Date {
      constructor (...args: any[]) {
        const hasNoOffset = typeof args[0] === 'string' && /T[\d:.]+$/.test(args[0])
        super(...(hasNoOffset ? [`${args[0]}-07:00`] : args) as [])
      }
    })
  })
  afterAll(() => { vi.unstubAllGlobals() })

  it.each([
    ['5:30 pm, already the next day in UTC', '2027-03-06T00:30:00', '2027-03-05', '5:30 pm'],
    ['the same with microseconds', '2027-03-06T00:30:00.123456', '2027-03-05', '5:30 pm'],
    ['noon', '2027-03-05T19:00:00', '2027-03-05', '12:00 pm'],
    ['an expiry date', '2027-03-05T23:59:59', '2027-03-05', '4:59 pm'],
    ['a start date', '2026-03-10T08:00:00', '2026-03-10', '1:00 am'],
    ['5:30 pm in standard time, before 2026-03-08', '2026-01-16T01:30:00', '2026-01-15', '5:30 pm']
  ])('%s', (_, utc, date, time) => {
    for (const value of [utc, `${utc}Z`, `${utc}+00:00`, new Date(`${utc}Z`)]) {
      expect(dateToStringPacific(value)).toBe(date)
      expect(dateToString(value, 'y-MM-dd', true)).toBe(date)
      expect(dateToString(value, 'a', true).replace(/\s/g, ' ')).toBe(time)
    }
  })

  it('keeps a date that has no time as it is', () => {
    expect(dateToString('2027-03-05', 'y-MM-dd', true)).toBe('2027-03-05')
    expect(dateToString('2027-03-05')).toBe('2027-03-05')
  })

  it('formats a date picked in the browser without converting it', () => {
    expect(dateToString(new Date(2027, 2, 5))).toBe('2027-03-05')
  })
})
