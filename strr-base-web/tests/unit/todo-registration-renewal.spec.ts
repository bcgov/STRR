import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Settings } from 'luxon'
import { RegistrationTodoType } from '~/enums/registration-todo-type'
import { ApplicationStatus } from '~/enums/application-status'
import { RegistrationStatus } from '~/enums/registration-status'

const getRegistrationToDos = vi.fn()
vi.stubGlobal('useStrrApi', () => ({ getRegistrationToDos }))
vi.stubGlobal('RegistrationTodoType', RegistrationTodoType)
vi.stubGlobal('ApplicationStatus', ApplicationStatus)
vi.stubGlobal('RegistrationStatus', RegistrationStatus)

const { getTodoRegistration, isRenewalPeriodClosed } = await import('../../app/utils/todoItems')

const draftTask = (detail?: string) => ({ task: { type: RegistrationTodoType.REGISTRATION_RENEWAL_DRAFT, detail } })
const paymentTask = (detail?: string) =>
  ({ task: { type: RegistrationTodoType.REGISTRATION_RENEWAL_PAYMENT_PENDING, detail } })

describe('getTodoRegistration renewal to-dos', () => {
  beforeEach(() => getRegistrationToDos.mockReset())

  it('returns the draft and payment to-dos with their application numbers', async () => {
    getRegistrationToDos.mockResolvedValue({ todos: [draftTask('456'), paymentTask('789')] })

    expect(await getTodoRegistration(7)).toEqual({
      hasRenewalTodo: false,
      hasRenewalDraft: true,
      hasRenewalPaymentPending: true,
      renewalDraftId: '456',
      renewalPaymentPendingId: '789'
    })
    expect(getRegistrationToDos).toHaveBeenCalledWith(7)
  })

  it('ignores draft and payment to-dos that have no application number', async () => {
    getRegistrationToDos.mockResolvedValue({ todos: [draftTask(), paymentTask()] })

    expect(await getTodoRegistration(7)).toMatchObject({
      hasRenewalDraft: false,
      hasRenewalPaymentPending: false,
      renewalDraftId: null,
      renewalPaymentPendingId: null
    })
  })

  it('returns the renewal window from /todos, if the API sends one', async () => {
    const renewalWindow = { startDate: '2027-01-15', hasStarted: false }
    getRegistrationToDos.mockResolvedValueOnce({ todos: [], renewalWindow })
    getRegistrationToDos.mockResolvedValueOnce({ todos: [] })

    expect((await getTodoRegistration(7)).renewalWindow).toEqual(renewalWindow)
    expect((await getTodoRegistration(7)).renewalWindow).toBeUndefined()
  })
})

describe('isRenewalPeriodClosed', () => {
  // Stored as 23:59:59 UTC, which is 16:59 on 2027-07-14 in Vancouver; the window's last day is 2030-07-14
  const expired = { status: RegistrationStatus.EXPIRED, expiryDate: '2027-07-14T23:59:59Z' } as ApiRegistrationResp

  afterEach(() => vi.useRealTimers())

  it.each([
    ['2030-07-14T23:59:59Z', false], // 16:59 on the last day in Vancouver
    ['2030-07-15T06:59:59Z', false], // 23:59:59 on the last day in Vancouver
    ['2030-07-15T07:00:00Z', true] // midnight in Vancouver, when the API closes the window
  ])('at %s returns %s, matching the API', (now, closed) => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(now))
    expect(isRenewalPeriodClosed(expired)).toBe(closed)
  })

  it('reads an expiry with no offset as UTC, whatever the browser time zone', () => {
    // The API sends the expiry with no offset. Read in Alaska time it would be 00:59 on 2027-07-15 in Vancouver.
    Settings.defaultZone = 'America/Anchorage'
    try {
      vi.useFakeTimers()
      vi.setSystemTime(new Date('2030-07-15T07:00:00Z')) // midnight in Vancouver, after the last day
      expect(isRenewalPeriodClosed({ ...expired, expiryDate: '2027-07-14T23:59:59' })).toBe(true)
    } finally {
      Settings.defaultZone = 'system'
    }
  })

  it('returns false for a registration that is not expired', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2031-01-01T00:00:00Z'))
    expect(isRenewalPeriodClosed({ ...expired, status: RegistrationStatus.ACTIVE })).toBe(false)
  })
})
