/**
 * Helpers for unit tests of code that strr-base-web gets from @daxiom/nuxt-core-layer-test.
 *
 * These helpers load each file from wherever Nuxt would: strr-base-web's own app/ first, then the layer package.
 * The same tests therefore still run if that code is ever moved into strr-base-web.
 */
import { existsSync, readdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { computed, isRef, nextTick, reactive, readonly, ref, toValue, unref, watch } from 'vue'
import { vi } from 'vitest'

const baseWebDir = resolve(__dirname, '../../..')
const ownAppDir = join(baseWebDir, 'app')
const layerAppDir = join(baseWebDir, 'node_modules/@daxiom/nuxt-core-layer-test/app')

/** Absolute path of an app file as Nuxt resolves it (e.g. 'plugins/auth-api.ts'). */
export function layerFile (path: string): string {
  const own = join(ownAppDir, path)
  return existsSync(own) ? own : join(layerAppDir, path)
}

/** Imports an app file as Nuxt resolves it. */
export function importLayerFile<T = Record<string, any>> (path: string): Promise<T> {
  return import(/* @vite-ignore */ layerFile(path))
}

/** Imports a plugin or middleware and returns its function (the stubbed define* helpers return it as-is). */
export async function importDefault<T = (...args: any[]) => any> (path: string): Promise<T> {
  return (await importLayerFile<{ default: T }>(path)).default
}

/** Makes the Vue APIs that Nuxt auto-imports available as globals. */
export function stubVueGlobals () {
  const vueGlobals = { ref, computed, reactive, readonly, watch, toValue, unref, isRef, nextTick }
  for (const [name, value] of Object.entries(vueGlobals)) {
    vi.stubGlobal(name, value)
  }
}

/** Makes every export of the app's enums available as globals, as Nuxt auto-imports them. */
export async function stubEnums () {
  const files = new Set([ownAppDir, layerAppDir]
    .map(dir => join(dir, 'enums'))
    .filter(existsSync)
    .flatMap(dir => readdirSync(dir).filter(file => file.endsWith('.ts'))))
  const modules = await Promise.all([...files].map(file => importLayerFile(`enums/${file}`)))
  for (const [name, value] of modules.flatMap(mod => Object.entries(mod))) {
    vi.stubGlobal(name, value)
  }
}

export interface NuxtStubs {
  runtimeConfig: { public: Record<string, any> }
  appConfig: Record<string, any>
  route: { path: string, fullPath: string, query: Record<string, any>, meta: Record<string, any> }
  nuxtApp: Record<string, any>
  navigateTo: ReturnType<typeof vi.fn>
}

/** Stubs the Nuxt globals the layer code uses, backed by objects each test can change. */
export function stubNuxt (): NuxtStubs {
  const stubs: NuxtStubs = {
    runtimeConfig: { public: {} },
    appConfig: {},
    route: { path: '/en-CA/', fullPath: '/en-CA/', query: {}, meta: {} },
    nuxtApp: {},
    navigateTo: vi.fn()
  }
  vi.stubGlobal('defineNuxtPlugin', (plugin: unknown) => plugin)
  vi.stubGlobal('defineNuxtRouteMiddleware', (middleware: unknown) => middleware)
  vi.stubGlobal('useRuntimeConfig', () => stubs.runtimeConfig)
  vi.stubGlobal('useAppConfig', () => stubs.appConfig)
  vi.stubGlobal('useRoute', () => stubs.route)
  vi.stubGlobal('useNuxtApp', () => stubs.nuxtApp)
  vi.stubGlobal('navigateTo', stubs.navigateTo)
  vi.stubGlobal('useLocalePath', () => (path: string) => `/en-CA${path}`)
  stubVueGlobals()
  return stubs
}

/** A stand-in for the keycloak-js instance the layer creates and provides as $keycloak. */
export function createKeycloakMock () {
  return {
    authenticated: true as boolean | undefined,
    token: 'test-token' as string | undefined,
    tokenParsed: undefined as Record<string, any> | undefined,
    onTokenExpired: undefined as undefined | (() => Promise<void>),
    init: vi.fn().mockResolvedValue(true),
    login: vi.fn().mockResolvedValue(undefined),
    logout: vi.fn().mockResolvedValue(undefined),
    updateToken: vi.fn().mockResolvedValue(true),
    isTokenExpired: vi.fn().mockReturnValue(false)
  }
}
