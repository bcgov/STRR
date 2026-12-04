import { beforeEach, describe, expect, it, vi } from 'vitest'
import { RegistrationTodoType } from '~/enums/registration-todo-type'
import { ApplicationStatus } from '~/enums/application-status'

const getRegistrationToDos = vi.fn()
vi.stubGlobal('useStrrApi', () => ({ getRegistrationToDos }))
vi.stubGlobal('RegistrationTodoType', RegistrationTodoType)
vi.stubGlobal('ApplicationStatus', ApplicationStatus)

const { getTodoRegistration } = await import('../../app/utils/todoItems')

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
