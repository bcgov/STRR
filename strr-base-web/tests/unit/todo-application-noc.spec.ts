import { afterEach, describe, expect, it, vi } from 'vitest'
import { Settings } from 'luxon'
import en from '../../i18n/locales/en-CA'
import { ApplicationStatus } from '~/enums/application-status'
import { ApplicationType } from '~/enums/application-type'
import { dateToString } from '~/utils/date'

const translate = (key: string) => key.split('.').reduce((node: any, part) => node?.[part], en) ?? key
vi.stubGlobal('useNuxtApp', () => ({ $i18n: { t: translate } }))
vi.stubGlobal('useLocalePath', () => (path: string) => path)
vi.stubGlobal('dateToString', dateToString)
vi.stubGlobal('ApplicationStatus', ApplicationStatus)
vi.stubGlobal('ApplicationType', ApplicationType)

const { getTodoApplication } = await import('../../app/utils/todoItems')

describe('getTodoApplication NOC to-do', () => {
  afterEach(() => { Settings.defaultZone = 'system' })

  it.each([
    [ApplicationStatus.NOC_PENDING, 'UTC'],
    [ApplicationStatus.NOC_PENDING, 'America/Vancouver'],
    [ApplicationStatus.PROVISIONAL_REVIEW_NOC_PENDING, 'UTC']
  ])('shows the Vancouver due date for %s, with the browser in %s', (status, browserZone) => {
    Settings.defaultZone = browserZone
    const header = { status, nocEndDate: '2026-04-30T06:59:59+00:00' } as unknown as ApplicationHeader

    const [todo] = getTodoApplication('', '', header, ApplicationType.HOST)

    expect(todo!.title).toBe('Notice of Consideration - Due: April 29, 2026 at 11:59 pm PT')
  })
})
