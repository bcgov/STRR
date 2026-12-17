import { z } from 'zod'

export const MAX_URL_LENGTH = 2048

export const httpRegex = /^(https?:\/\/)([\w-]+(\.[\w-]+)+\.?(:\d+)?(\/.*)?)$/i

export const getOptionalUrl = (message: string) =>
  z.string().refine(e => e.trim() === '' || httpRegex.test(e), message)

export const getRequiredUrl = (message: string, maxLengthMessage?: string) =>
  z.string().max(MAX_URL_LENGTH, maxLengthMessage).refine(e => e.trim() !== '' && httpRegex.test(e), message)
