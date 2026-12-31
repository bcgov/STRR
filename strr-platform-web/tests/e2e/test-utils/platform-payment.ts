import { expect, type Page } from '@playwright/test'

export async function fillPlatformApplication (page: Page, name: string) {
  const email = 'strr-payment-qa@example.com'
  const next = page.getByRole('button', { name: 'Next', exact: true })
  await page.getByTestId('completing-party-radio-group').getByRole('radio', { name: 'Yes', exact: true }).check()
  await page.getByTestId('platform-primary-rep-position').fill('QA representative')
  await page.getByTestId('phone-countryCode').fill('1')
  await page.getByRole('option', { name: /\+1\s*Canada/ }).click()
  await page.getByTestId('phone-number').pressSequentially('2505550100', { delay: 80 })
  await page.getByTestId('phone-number').press('Tab')
  await page.getByTestId('platform-primary-rep-party-email').fill(email)
  await page.getByTestId('platform-primary-rep-party-confirm-email').fill(email)
  await next.click()

  await page.getByTestId('platform-business-legal-name').fill(name)
  await page.getByTestId('platform-business-home-jur').fill('British Columbia')
  await page.getByTestId('platform-business-hasCpbc').getByRole('radio', { name: 'No', exact: true }).check()
  await page.getByTestId('platform-business-address-country').click()
  await page.getByRole('option', { name: 'Canada', exact: true }).click()
  await page.getByTestId('platform-business-address-street').fill('123 Test Street')
  await page.getByTestId('mailingAddress.city').fill('Victoria')
  await page.getByTestId('address-region-select').click()
  await page.getByRole('option', { name: 'British Columbia', exact: true }).click()
  await page.getByTestId('mailingAddress.postalCode').fill('V8W 9P6')
  await page.getByTestId('platform-business-hasRegOffAtt').getByRole('radio', { name: 'No', exact: true }).check()
  await page.getByTestId('platform-business-noncompliance-email').fill(email)
  await page.getByTestId('platform-business-takedown-email').fill(email)
  await next.click()

  await page.getByTestId('platform-brand-name-0').fill(name)
  await page.getByTestId('platform-brand-site-0').fill('https://example.com/strr-payment-qa')
  await page.getByTestId('platform-listingSize').getByRole('radio', { name: '249 or less', exact: true }).check()
  await next.click()
  await page.getByTestId('confirmation-checkbox').check()
}

export function readSandboxCard () {
  try {
    const fixture = JSON.parse(process.env.CYPRESS_CREDITCARD || '')
    const number = String(fixture.ccnumber).replace(/\s/g, '')
    const cvv = String(fixture.cvv).trim()
    const month = Number(fixture.expirymonth)
    const year = Number(String(fixture.expiryyear).length === 2 ? '20' + fixture.expiryyear : fixture.expiryyear)
    const type = /^4/.test(number) ? 'VI' : /^[25]/.test(number) ? 'MC' : /^3[47]/.test(number) ? 'AM' : undefined
    if (!type || !/^\d{13,19}$/.test(number) || !/^\d{3,4}$/.test(cvv) ||
        !Number.isInteger(month) || month < 1 || month > 12 || !Number.isInteger(year) ||
        year < 2000 || year > 2099 || new Date(year, month, 1) <= new Date()) {
      throw new Error('Invalid sandbox card fields')
    }
    return { type, number, cvv, month: String(month).padStart(2, '0'), year: String(year).slice(-2) }
  } catch {
    throw new Error('A current Cypress sandbox card fixture is required')
  }
}

const sandboxGateways = ['https://checkout.bam.shift4api.net', 'https://web.na.bambora.com']

export async function verifyTestMerchant (page: Page) {
  await page.waitForURL(url => sandboxGateways.includes(url.origin))
  await expect(page.getByText('Account paybc_testp is in test mode', { exact: true })).toBeVisible()
}

export async function paySandboxInvoice (page: Page, card: ReturnType<typeof readSandboxCard>) {
  await verifyTestMerchant(page)
  const amount = Number((await page.locator('#trnAmount').inputValue()).replace(/[^\d.]/g, ''))
  expect(amount).toBeGreaterThan(0)
  expect(amount).toBeLessThan(1000)
  try {
    await page.locator('#trnCardType').selectOption(card.type)
    await page.locator('#trnCardNumber').fill(card.number)
    await page.locator('#trnExpMonth').selectOption(card.month)
    await page.locator('#trnExpYear').selectOption(card.year)
    await verifyTestMerchant(page)
    await page.locator('#trnCardCvd').fill(card.cvv)
    await page.locator('#submitButton').click()
  } catch {
    throw new Error('Sandbox card entry or submission failed')
  }
}
