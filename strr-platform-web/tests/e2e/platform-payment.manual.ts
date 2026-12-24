import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'
import type { ApiApplicationsListResp } from '../../../strr-base-web/app/interfaces/strr-api'
import {
  fillPlatformApplication, paySandboxInvoice, readSandboxCard, verifyTestMerchant
} from './test-utils/platform-payment'

const target = process.env.STRR_PAYMENT_ENV ?? (process.argv.includes('--list') ? 'test' : undefined)
if (target !== 'test' && target !== 'uat') {
  throw new Error('Set STRR_PAYMENT_ENV to test or uat.')
}

// UAT uses the TEST payment and login services with its own STRR API.
const testServices = {
  accountPortal: 'https://test.account.bcregistry.gov.bc.ca',
  payApi: 'https://pay-api-test-129641755850.northamerica-northeast1.run.app',
  keycloak: 'https://test.loginproxy.gov.bc.ca'
}
const { baseURL, api, accountPortal, payApi, keycloak } = {
  test: {
    ...testServices,
    baseURL: 'https://test.platform.shorttermrental.registry.gov.bc.ca',
    api: 'https://strr-api-test-166050292631.northamerica-northeast1.run.app'
  },
  uat: {
    ...testServices,
    baseURL: 'https://uat.platform.shorttermrental.registry.gov.bc.ca',
    api: 'https://strr-api-uat-5g4775umoq-nn.a.run.app'
  }
}[target]
const payBc = 'https://paytestp.gov.bc.ca'

async function signIn (page: Page) {
  await page.goto(baseURL + '/en-CA/auth/login')
  const login = page.getByRole('button', { name: 'Continue with BC Services Card', exact: true })
  await expect(login).toBeVisible()
  const config = await page.evaluate(() => {
    const nuxt = window as Window & { __NUXT__: { config: { public: Record<string, string> } } }
    const { baseUrl, strrApiURL, paymentPortalUrl, keycloakAuthUrl, payApiURL } = nuxt.__NUXT__.config.public
    return [baseUrl, strrApiURL, paymentPortalUrl, keycloakAuthUrl, payApiURL].map(url => new URL(url).origin)
  })
  expect(config).toEqual([baseURL, api, accountPortal, keycloak, payApi])
  await login.click()
  await page.getByRole('button', { name: 'Log in with Test with username and password', exact: true }).click()
  const { PLAYWRIGHT_TEST_BCSC_USERNAME: username, PLAYWRIGHT_TEST_BCSC_PASSWORD: password } = process.env
  if (!username || !password) { throw new Error('Missing BCSC test login') }
  try {
    await page.waitForURL(url => url.origin === 'https://idtest.gov.bc.ca')
    await page.getByLabel('Email or username', { exact: true }).fill(username)
    expect(new URL(page.url()).origin).toBe('https://idtest.gov.bc.ca')
    await page.getByLabel('Password', { exact: true }).fill(password)
    await page.getByRole('button', { name: 'Continue', exact: true }).click()
    await page.waitForURL(url => url.origin === baseURL && !url.pathname.endsWith('/auth/login'))
  } catch {
    throw new Error('Could not sign in using the BCSC test identity')
  }
  await page.goto(baseURL + '/en-CA/auth/account/choose-existing')
  await page.getByRole('button', { name: 'Use this Account, STRR_TEST_29', exact: true }).click()
  await page.waitForURL(url => url.origin === baseURL && !url.pathname.includes('/auth/'))
}

async function startPayment (page: Page, buttonName: string, dashboard: string) {
  const [handoff] = await Promise.all([
    page.waitForRequest(req => req.isNavigationRequest() && new URL(req.url()).origin === accountPortal &&
      new URL(req.url()).pathname.startsWith('/makepayment/')),
    page.getByRole('button', { name: buttonName, exact: true }).click()
  ])
  const [, , invoice, returnUrl] = new URL(handoff.url()).pathname.split('/')
  expect(invoice).toMatch(/^\d+$/)
  expect(decodeURIComponent(returnUrl)).toBe(dashboard)
  await page.waitForURL(url => url.origin === payBc)
  await page.getByRole('button', { name: 'Proceed To Pay', exact: true }).click()
  await verifyTestMerchant(page)
  return invoice
}

async function cancelPayment (page: Page, invoice: string, dashboard: string) {
  await page.locator('#cancelButton').click()
  await page.waitForURL(url =>
    url.origin === accountPortal && url.pathname.startsWith('/returnpayment/' + invoice + '/'))
  await expect(page.getByText('Payment Cancelled', { exact: true })).toBeVisible()
  await page.getByText('Ok', { exact: true }).click()
  await page.waitForURL(url => url.origin + url.pathname === dashboard)
  await expect(page.getByRole('button', { name: 'Pay Now', exact: true })).toBeVisible()
}

async function readApplicationAfterReload (page: Page, name: string) {
  const [list] = await Promise.all([
    page.waitForResponse((response) => {
      const url = new URL(response.url())
      return response.request().method() === 'GET' && url.origin === api && url.pathname === '/applications' &&
        url.searchParams.get('registrationType') === 'PLATFORM'
    }),
    page.reload()
  ])
  expect(list.ok()).toBe(true)
  const { applications }: ApiApplicationsListResp = await list.json()
  const header = applications.find(app => app.registration.businessDetails.legalName === name)?.header
  if (!header) { throw new Error('Synthetic Platform application missing after reload') }
  await expect(page.getByTestId('h1')).toContainText(name)
  return header
}

test('resuming a Platform payment returns to the dashboard with the same paid invoice and a receipt', async ({
  page
}) => {
  if (Number(process.env.GITHUB_RUN_ATTEMPT || '1') !== 1) { throw new Error('Run a fresh dispatch for a new invoice') }
  const name = 'STRR Platform payment QA ' + (process.env.GITHUB_RUN_ID || randomUUID())
  const dashboard = baseURL + '/en-CA/platform/dashboard'
  const card = readSandboxCard()
  await test.step('Sign in to the sandbox account', async () => {
    await signIn(page)
    const [accountRequest] = await Promise.all([
      page.waitForRequest((request) => {
        const url = new URL(request.url())
        return request.method() === 'GET' && url.origin === payApi && url.pathname.startsWith('/api/v1/accounts/')
      }),
      page.goto(baseURL + '/en-CA/platform/application?override=true')
    ])
    const account = await accountRequest.response()
    if (!account?.ok()) { throw new Error('Cannot verify the sandbox account payment method') }
    expect((await account.json()).paymentMethod).toBe('DIRECT_PAY')
  })

  const unpaid = await test.step('Submit a fresh application and cancel its first checkout', async () => {
    await fillPlatformApplication(page, name)
    const [submission, invoice] = await Promise.all([
      page.waitForRequest(req => req.method() === 'POST' && req.url() === api + '/applications'),
      startPayment(page, 'Submit & Pay', dashboard)
    ])
    const { header, registration } = submission.postDataJSON()
    expect(await submission.headerValue('isDraft')).not.toBe('true')
    expect(header.paymentMethod).toBe('DIRECT_PAY')
    expect(header.registrationId).toBeUndefined()
    expect(registration.registrationType).toBe('PLATFORM')
    expect(registration.businessDetails.legalName).toBe(name)
    await cancelPayment(page, invoice, dashboard)
    const application = await readApplicationAfterReload(page, name)
    expect(application.status).toBe('PAYMENT_DUE')
    expect(application.paymentStatus).toBe('CREATED')
    expect(String(application.paymentToken)).toBe(invoice)
    return application
  })

  const invoice = String(unpaid.paymentToken)
  await test.step('Cancel the resumed invoice and return to the same dashboard', async () => {
    expect(await startPayment(page, 'Pay Now', dashboard)).toBe(invoice)
    await cancelPayment(page, invoice, dashboard)
    await expect(page.getByTestId('h1')).toContainText(name)
  })

  await test.step('Pay the same invoice and verify it after reload', async () => {
    expect(await startPayment(page, 'Pay Now', dashboard)).toBe(invoice)
    await paySandboxInvoice(page, card)
    await page.waitForURL(url => url.origin + url.pathname === dashboard, { timeout: 90000 })
    await expect(page.getByTestId('h1')).toContainText(name)
    // The dashboard can refresh payment details after the first application list was fetched.
    await expect.poll(async () => {
      const paid = await readApplicationAfterReload(page, name)
      expect(paid.applicationNumber).toBe(unpaid.applicationNumber)
      expect(String(paid.paymentToken)).toBe(invoice)
      return paid.paymentStatus
    }, { timeout: 60_000, intervals: [2000, 5000] }).toBe('COMPLETED')
  })

  await test.step('Download the receipt for the same application', async () => {
    const receiptUrl = api + '/applications/' + unpaid.applicationNumber + '/payment/receipt'
    const [receipt, download] = await Promise.all([
      page.waitForResponse(response => response.url() === receiptUrl),
      page.waitForEvent('download'),
      page.getByRole('button', { name: 'Download Receipt', exact: true }).click()
    ])
    expect(receipt.ok()).toBe(true)
    const file = await readFile((await download.path())!)
    expect(file.subarray(0, 5).toString()).toBe('%PDF-')
    expect(file.length).toBeGreaterThan(500)
  })
})
