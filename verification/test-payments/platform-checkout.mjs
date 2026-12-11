import { expect } from '@playwright/test'
import { createHash } from 'node:crypto'
import { writeFile } from 'node:fs/promises'

export function loadTestCard(secrets) {
  let fixture
  try { fixture = JSON.parse(process.env.CYPRESS_CREDITCARD || '') }
  catch { throw new Error('The stored Cypress card fixture is missing or is not valid JSON') }
  const number = String(fixture.ccnumber || '').replace(/\s/g, '')
  const cvv = String(fixture.cvv || '').trim()
  secrets.push(process.env.CYPRESS_CREDITCARD, String(fixture.ccnumber || ''), number, cvv)
  const month = Number(fixture.expirymonth)
  let year = Number(fixture.expiryyear)
  if (year < 100) year += 2000
  if (!/^\d{13,19}$/.test(number) || !/^\d{3,4}$/.test(cvv) || !(month >= 1 && month <= 12) || !(year >= 2000)) {
    throw new Error('The stored Cypress card fixture does not contain usable card fields')
  }
  if (new Date(year, month, 1) <= new Date()) {
    throw new Error('The stored Cypress test card has expired; an updated sandbox fixture is required')
  }
  return { number, cvv, month, year }
}

// Observe only status metadata for the explicitly created TEST synthetic application.
export function observeApplication(page, result) {
  result.applicationResponses = []
  const pending = []
  page.on('response', response => {
    const url = new URL(response.url())
    const applicationPath = '/applications/' + result.applicationNumber
    if (url.origin !== 'https://strr-api-uat-5g4775umoq-nn.a.run.app' ||
        ![applicationPath, applicationPath + '/payment-details'].includes(url.pathname)) return
    const entry = { status: response.status() }
    result.applicationResponses.push(entry)
    if (response.ok()) pending.push(response.json().then(body => {
      if (body.header) {
        entry.applicationStatus = body.header.status
        entry.paymentStatus = body.header.paymentStatus
        entry.invoiceId = body.header.paymentToken
      }
    }).catch(() => {}))
  })
  return pending
}

// Preserve the real API response, recording its identity before the app redirects.
export async function captureApplicationSubmission(page, result, submit) {
  const registrationType = { host: 'HOST', platform: 'PLATFORM', strata: 'STRATA_HOTEL' }[result.name]
  if (!registrationType) throw new Error('Unsupported application checkout')
  let failure
  let claimed = false
  await page.route(url => url.origin === 'https://strr-api-uat-5g4775umoq-nn.a.run.app' &&
    url.pathname === '/applications', async route => {
    const request = route.request()
    if (request.method() !== 'POST') return route.continue()
    try {
      if (claimed || result.submissionAttempted) throw new Error('Refusing a duplicate application submission')
      claimed = true
      const body = request.postDataJSON()
      expect(result.stage).toBe(result.name + '-submit')
      expect(body.registration.registrationType).toBe(registrationType)
      expect(result.name === 'host' ? body.registration.unitAddress.nickname : body.registration.businessDetails.legalName).toBe(result.testFixture)
      expect(body.header.paymentMethod).toBe('DIRECT_PAY')
      expect(body.header.applicationType).toBeUndefined()
      expect(body.header.registrationId).toBeUndefined()
      expect(await request.headerValue('isDraft')).not.toBe('true')
      result.submissionAttempted = true
      await checkpoint(result)
      const response = await route.fetch({ maxRetries: 0, maxRedirects: 0, timeout: 60000 })
      result.submissionStatus = response.status()
      await checkpoint(result)
      expect(response.ok()).toBe(true)
      const application = await response.json()
      result.applicationNumber = application.header.applicationNumber
      result.invoiceId = application.header.paymentToken
      result.initialStatus = application.header.status
      await checkpoint(result)
      expect(application.registration.registrationType).toBe(registrationType)
      expect(result.name === 'host' ? application.registration.unitAddress.nickname : application.registration.businessDetails.legalName).toBe(result.testFixture)
      expect(/^\d+$/.test(String(result.applicationNumber))).toBe(true)
      expect(result.initialStatus).toBe('PAYMENT_DUE')
      expect(Number(result.invoiceId)).toBeGreaterThan(0)
      result.submissionCaptured = true
      await checkpoint(result)
      await route.fulfill({ response })
    } catch (error) {
      failure = error
      await route.abort('failed').catch(() => {})
    }
  })
  await submit()
  await expect.poll(() => Boolean(failure || result.submissionCaptured), { timeout: 65000 }).toBe(true)
  if (failure) throw failure
}

const sandboxGateways = new Set(['https://checkout.bam.shift4api.net', 'https://web.na.bambora.com'])

function observeCheckoutOrigins(page, result) {
  const known = new Map([
    ['https://uat.platform.shorttermrental.registry.gov.bc.ca', 'platform'], ['https://test.account.bcregistry.gov.bc.ca', 'account-portal'],
    ['https://paytestp.gov.bc.ca', 'paybc-test'], ['https://checkout.bam.shift4api.net', 'shift4'],
    ['https://web.na.bambora.com', 'bambora']
  ])
  result.checkoutOrigins = []
  page.on('framenavigated', frame => {
    if (frame !== page.mainFrame()) return
    const label = known.get(new URL(frame.url()).origin) || 'other'
    if (result.checkoutOrigins.at(-1) !== label && result.checkoutOrigins.length < 20) result.checkoutOrigins.push(label)
  })
}

async function openTestGateway(page, result) {
  result.stage = 'wait-for-paybc-test'
  await page.waitForURL(url => url.origin === 'https://paytestp.gov.bc.ca', { timeout: 60000 })
  result.stage = 'proceed-to-test-merchant'
  await page.getByRole('button', { name: 'Proceed To Pay', exact: true }).click()
  result.stage = 'wait-for-approved-gateway'
  await page.waitForURL(url => sandboxGateways.has(url.origin), { timeout: 60000 })
  result.stage = 'verify-test-merchant'
  await expect(page.getByText('Account paybc_testp is in test mode', { exact: true })).toBeVisible()
  expect(sandboxGateways.has(new URL(page.url()).origin)).toBe(true)
  result.gatewayTestModeVerified = true
}

export async function paySandboxCard(page, result, card) {
  await openTestGateway(page, result)
  const amount = Number((await page.locator('#trnAmount').inputValue()).replace(/[^0-9.]/g,''))
  expect(amount).toBeGreaterThan(0)
  expect(amount).toBeLessThan(1000)
  result.amount = amount
  result.stage = 'submit-sandbox-card'
  const cardType = card.number.startsWith('4') ? 'VI' : /^[25]/.test(card.number) ? 'MC' : /^3[47]/.test(card.number) ? 'AM' : undefined
  if (!cardType) throw new Error('Stored sandbox card type is not supported by this verification')
  await page.locator('#trnCardType').selectOption(cardType)
  await page.locator('#trnCardNumber').fill(card.number)
  await page.locator('#trnExpMonth').selectOption(String(card.month).padStart(2,'0'))
  await page.locator('#trnExpYear').selectOption(String(card.year).slice(-2))
  await page.locator('#trnCardCvd').fill(card.cvv)
  result.cardSubmittedAt = new Date().toISOString()
  await checkpoint(result)
  await page.locator('#submitButton').click()
}

export async function verifyPaidApplication(page, result, dashboard) {
  result.stage = 'verify-payment-return'
  const appOrigin = new URL(dashboard).origin
  await page.waitForURL(url => url.origin === appOrigin, { timeout: 90000 })
  const location = new URL(page.url())
  result.actualReturnUrl = location.origin + location.pathname
  result.actualReturnQueryPresent = Boolean(location.search)
  const notFound = page.getByText(/^(?:404(?:\s|[-:]).*|404|page not found[.!]?|this page could not be found[.!]?)$/i).first()
  const fixtureHeading = page.getByTestId('h1').filter({ hasText: result.testFixture })
  await Promise.any([fixtureHeading.waitFor({ state: 'visible', timeout: 30000 }), notFound.waitFor({ state: 'visible', timeout: 30000 })]).catch(() => {})
  result.landing404 = await notFound.isVisible() || /(?:^|\b)(?:page not found|404 not found|404 [-–] page)/i.test(await page.locator('body').innerText())
  result.dashboardVisibleOnLanding = await fixtureHeading.isVisible()
  const settled = new URL(page.url())
  result.settledReturnUrl = settled.origin + settled.pathname
  result.returnedToCorrectApplication = result.settledReturnUrl === dashboard && result.dashboardVisibleOnLanding && !result.landing404
  await checkpoint(result)
  if (!result.returnedToCorrectApplication) {
    await page.goto(dashboard, { waitUntil: 'domcontentloaded' })
    result.recoveredManually = true
  }
  await expect(fixtureHeading).toBeVisible({ timeout: 30000 })
  result.stage = 'verify-receipt'
  const [response, download] = await Promise.all([
    page.waitForResponse(response => response.request().method() === 'GET' && response.url() ===
      'https://strr-api-uat-5g4775umoq-nn.a.run.app/applications/' + result.applicationNumber + '/payment/receipt', { timeout: 45000 }),
    page.waitForEvent('download', { timeout: 45000 }),
    page.getByRole('button', { name: 'Download Receipt', exact: true }).click()
  ])
  const stream = await download.createReadStream()
  const chunks = []
  for await (const chunk of stream) chunks.push(chunk)
  const file = Buffer.concat(chunks)
  result.receipt = {
    status: response.status(),
    downloadBytes: file.length,
    pdf: file.subarray(0, 5).toString() === '%PDF-',
    sha256: createHash('sha256').update(file).digest('hex')
  }
  expect(response.ok()).toBe(true)
  expect(result.receipt.pdf).toBe(true)
  expect(result.receipt.downloadBytes).toBeGreaterThan(500)
  result.receipt.result = 'passed'
  result.stage = 'verify-payment-persistence'
  const [appList] = await Promise.all([
    page.waitForResponse(response => {
      const url = new URL(response.url())
      return response.request().method() === 'GET' && url.origin === 'https://strr-api-uat-5g4775umoq-nn.a.run.app' &&
        url.pathname === '/applications' && url.searchParams.get('registrationType') === 'PLATFORM'
    }, { timeout: 45000 }),
    page.reload({ waitUntil: 'domcontentloaded' })
  ])
  expect(appList.status()).toBe(200)
  const { applications } = await appList.json()
  const application = applications.find(item => String(item.header.applicationNumber) === String(result.applicationNumber))
  expect(application).toBeDefined()
  expect(String(application.header.applicationNumber)).toBe(String(result.applicationNumber))
  expect(application.registration.businessDetails.legalName).toBe(result.testFixture)
  expect(application.header.paymentStatus).toBe('COMPLETED')
  expect(Number(application.header.paymentToken)).toBe(Number(result.invoiceId))
  result.persistedApplication = { applicationStatus: application.header.status, paymentStatus: application.header.paymentStatus, invoiceId: application.header.paymentToken }
  await expect(page.getByTestId('h1')).toContainText(result.testFixture, { timeout: 30000 })
  await expect(page.getByRole('button', { name: 'Download Receipt', exact: true })).toBeVisible()
  result.paymentResult = 'passed'
  result.persistedAfterReload = true
  result.completedAt = new Date().toISOString()
  await checkpoint(result)
}

// Creates one explicitly labelled non-production application through the UI.
// A failed run retains the application/invoice IDs so checkout can be resumed.
async function resumePayment(page, result, dashboard, accountOrigin) {
  const [handoff] = await Promise.all([
    page.waitForRequest(request => request.isNavigationRequest() && new URL(request.url()).origin === accountOrigin),
    page.getByRole('button', { name: 'Pay Now', exact: true }).click()
  ])
  const [, action, invoice, encodedReturn] = new URL(handoff.url()).pathname.split('/')
  expect(action).toBe('makepayment')
  expect(invoice).toBe(String(result.invoiceId))
  const target = new URL(decodeURIComponent(encodedReturn))
  expect(target.origin).toBe(new URL(dashboard).origin)
  return target
}

export async function preparePlatformCheckout(page, result, card) {
  const testName = 'REGBACKLOG-417 UAT Platform QA ' + process.env.GITHUB_RUN_ID
  const testEmail = 'strr-payment-qa@example.com'
  result.testFixture = testName
  result.stage = 'platform-contact-form'
  await page.getByTestId('completing-party-radio-group').getByRole('radio', { name: 'Yes', exact: true }).check()
  await page.getByTestId('platform-primary-rep-position').fill('TEST representative')
  await page.getByTestId('phone-countryCode').fill('1')
  await page.getByRole('option', { name: /\+1\s*Canada/ }).click()
  await page.getByTestId('phone-number').pressSequentially('2505550100', { delay: 80 })
  await page.getByTestId('phone-number').press('Tab')
  await expect(page.getByTestId('phone-number')).toHaveValue('(250) 555-0100')
  await page.getByTestId('platform-primary-rep-party-email').fill(testEmail)
  await page.getByTestId('platform-primary-rep-party-confirm-email').fill(testEmail)
  await page.getByRole('button', { name: 'Next', exact: true }).click()

  result.stage = 'platform-business-form'
  await page.getByTestId('platform-business-legal-name').fill(testName)
  await page.getByTestId('platform-business-home-jur').fill('British Columbia')
  // Selecting No is important: the existing smoke fixture uses CPBC exemption,
  // which waives the fee and does not test a payment.
  await page.getByTestId('platform-business-hasCpbc').getByRole('radio', { name: 'No', exact: true }).check()
  await page.getByTestId('platform-business-address-country').click()
  await page.getByRole('option', { name: 'Canada', exact: true }).click()
  await page.getByTestId('platform-business-address-street').fill('123 Test Street')
  await page.getByTestId('mailingAddress.city').fill('Victoria')
  await page.getByTestId('address-region-select').click()
  await page.getByRole('option', { name: 'British Columbia', exact: true }).click()
  await page.getByTestId('mailingAddress.postalCode').fill('V8W 9P6')
  await page.getByTestId('platform-business-hasRegOffAtt').getByRole('radio', { name: 'No', exact: true }).check()
  await page.getByTestId('platform-business-noncompliance-email').fill(testEmail)
  await page.getByTestId('platform-business-takedown-email').fill(testEmail)
  await page.getByRole('button', { name: 'Next', exact: true }).click()

  result.stage = 'platform-provider-form'
  await page.getByTestId('platform-brand-name-0').fill(testName)
  await page.getByTestId('platform-brand-site-0').fill('https://example.com/strr-payment-qa')
  await page.getByTestId('platform-listingSize').getByRole('radio', { name: '249 or less', exact: true }).check()
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await page.getByTestId('confirmation-checkbox').check()

  observeCheckoutOrigins(page, result)
  result.stage = 'platform-submit'
  await captureApplicationSubmission(page, result,
    () => page.getByRole('button', { name: 'Submit & Pay', exact: true }).click())
  const pending = observeApplication(page, result)
  const dashboard = 'https://uat.platform.shorttermrental.registry.gov.bc.ca/en-CA/platform/dashboard'
  const accountOrigin = 'https://test.account.bcregistry.gov.bc.ca'
  // Cancel at the observed test merchant before entering card fields.
  await openTestGateway(page, result)
  result.stage = 'cancel-at-test-merchant'
  await page.locator('#cancelButton').click()
  result.stage = 'wait-for-cancel-return'
  await page.waitForURL(url => url.origin === accountOrigin &&
    url.pathname.startsWith('/returnpayment/' + result.invoiceId + '/'), { timeout: 60000 })
  await expect(page.getByText('Payment Cancelled', { exact: true })).toBeVisible()
  result.cancellationConfirmedByPortal = true
  result.stage = 'confirm-cancelled-in-portal'
  await page.getByText('Ok', { exact: true }).click()
  result.stage = 'verify-unpaid-dashboard'
  await page.waitForURL(url => url.origin + url.pathname === dashboard, { timeout: 60000 })
  await expect(page.getByTestId('h1')).toContainText(result.testFixture, { timeout: 30000 })
  await expect(page.getByRole('button', { name: 'Pay Now', exact: true })).toBeVisible()
  await Promise.all(pending)
  expect(result.applicationResponses.some(r => r.applicationStatus === 'PAYMENT_DUE' &&
    r.paymentStatus === 'CREATED' && Number(r.invoiceId) === Number(result.invoiceId))).toBe(true)
  result.cancelReturnedUnpaid = true
  result.cancelReturnUrl = new URL(page.url()).origin + new URL(page.url()).pathname
  await checkpoint(result)
  result.stage = 'platform-resume-checkout'
  const cancelTarget = await resumePayment(page, result, dashboard, accountOrigin)
  result.resumeCancelEncodedUrl = cancelTarget.origin + cancelTarget.pathname
  await openTestGateway(page, result)
  result.stage = 'cancel-resumed-payment'
  await page.locator('#cancelButton').click()
  await page.waitForURL(url => url.origin === accountOrigin && url.pathname.startsWith('/returnpayment/' + result.invoiceId + '/'), { timeout: 60000 })
  await expect(page.getByText('Payment Cancelled', { exact: true })).toBeVisible()
  const responseCount = result.applicationResponses.length
  await page.getByText('Ok', { exact: true }).click()
  await page.waitForURL(url => url.origin === new URL(dashboard).origin, { timeout: 60000 })
  const cancelled = new URL(page.url())
  result.resumeCancelReturnUrl = cancelled.origin + cancelled.pathname
  const payNow = page.getByRole('button', { name: 'Pay Now', exact: true })
  const errorPage = page.getByText(/\b404\b/).first()
  await Promise.any([payNow.waitFor({ state: 'visible', timeout: 30000 }), errorPage.waitFor({ state: 'visible', timeout: 30000 })]).catch(() => {})
  result.resumeCancelLanding404 = await errorPage.isVisible()
  result.resumeCancelDashboard = await payNow.isVisible() && await page.getByTestId('h1').filter({ hasText: result.testFixture }).isVisible()
  await checkpoint(result)
  if (!result.resumeCancelDashboard) await page.goto(dashboard, { waitUntil: 'domcontentloaded' })
  await expect(payNow).toBeVisible()
  await expect.poll(() => result.applicationResponses.slice(responseCount).some(r => r.applicationStatus === 'PAYMENT_DUE' && r.paymentStatus === 'CREATED' && Number(r.invoiceId) === Number(result.invoiceId)), { timeout: 30000 }).toBe(true)
  result.resumeCancelSameInvoiceUnpaid = true
  result.stage = 'platform-resume-checkout'
  const target = await resumePayment(page, result, dashboard, accountOrigin)
  result.encodedReturnUrl = target.origin + target.pathname
  result.correctReturnEncoded = target.href === dashboard
  page.on('response', response => {
    const req = response.request()
    if (req.isNavigationRequest() && req.frame() === page.mainFrame() && new URL(response.url()).origin === target.origin && result.actualReturnStatus === undefined) result.actualReturnStatus = response.status()
  })
  await checkpoint(result)
  await paySandboxCard(page, result, card)
  await verifyPaidApplication(page, result, dashboard)
  result.stage = 'assert-actual-dashboard-returns'
  expect(result.resumeCancelDashboard).toBe(true)
  expect(result.resumeCancelLanding404).toBe(false)
  expect(result.correctReturnEncoded).toBe(true)
  expect(result.returnedToCorrectApplication).toBe(true)
}

// Only allowlisted synthetic transaction metadata is persisted before risky steps.
export async function checkpoint(result) {
  const keys = ['name', 'stage', 'testFixture', 'applicationNumber', 'invoiceId', 'initialStatus', 'settledReturnUrl', 'resumeCancelEncodedUrl', 'resumeCancelReturnUrl', 'resumeCancelLanding404', 'resumeCancelDashboard', 'resumeCancelSameInvoiceUnpaid', 'encodedReturnUrl', 'actualReturnUrl', 'actualReturnStatus', 'landing404', 'dashboardVisibleOnLanding', 'recoveredManually', 'cancelReturnUrl',
    'checkoutOrigins', 'correctReturnEncoded', 'alreadyPaid', 'submissionAttempted', 'submissionCaptured', 'submissionStatus', 'gatewayTestModeVerified', 'amount', 'cardSubmittedAt',
    'cancellationConfirmedByPortal', 'cancelReturnedUnpaid', 'paymentResult', 'completedAt']
  await writeFile(`results/${result.name}-transaction-checkpoint.json`, JSON.stringify(
    Object.fromEntries(keys.filter(key => result[key] !== undefined).map(key => [key, result[key]])), null, 2) + '\n')
}
