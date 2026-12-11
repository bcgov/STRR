/**
 * Stand-in for Nuxt's generated #imports in unit tests (aliased in vitest.config.ts).
 * It only exports the values that tested code imports from '#imports'; type-only imports need nothing.
 */
import { importLayerFile } from './layer'

export const { ErrorCategory } = await importLayerFile('enums/error-category.ts')
