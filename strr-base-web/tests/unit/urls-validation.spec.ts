import { describe, expect, it } from 'vitest'
import { getRequiredUrl, MAX_URL_LENGTH } from '~/utils/connect-validation/urls'

describe('getRequiredUrl', () => {
  const invalidUrlMsg = 'Invalid URL'
  const maxLenMsg = 'Website URL cannot exceed 2048 characters'
  const schema = getRequiredUrl(invalidUrlMsg, maxLenMsg)

  it('accepts valid URLs up to 2048 characters', () => {
    const prefix = 'https://example.com/'
    const maxLenUrl = prefix + 'a'.repeat(MAX_URL_LENGTH - prefix.length)
    expect(schema.safeParse(maxLenUrl).success).toBe(true)
  })

  it('rejects URLs exceeding 2048 characters with max length message', () => {
    const prefix = 'https://example.com/'
    const tooLongUrl = prefix + 'a'.repeat(MAX_URL_LENGTH + 1 - prefix.length)
    const result = schema.safeParse(tooLongUrl)
    expect(result.success).toBe(false)
    if (!result.success) {
      expect(result.error.issues[0]?.message).toBe(maxLenMsg)
    }
  })

  it('rejects empty or invalid URLs', () => {
    expect(schema.safeParse('').success).toBe(false)
    expect(schema.safeParse('not-a-url').success).toBe(false)
  })
})
