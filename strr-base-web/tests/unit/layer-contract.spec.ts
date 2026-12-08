// @vitest-environment node
/**
 * Checks that strr-base-web still gets everything @daxiom/nuxt-core-layer-test gave it, resolved the same way,
 * whether those files come from the layer package or have been moved into strr-base-web (REGBACKLOG-465).
 *
 * tests/layer-contract/fixture.json records what the layer provided before the move; collect.mjs asks Nuxt
 * what it resolves now. A failure here means the move dropped or changed something: fix the move, or, if the
 * change is intended, explain it in the PR and update the fixture entry by hand.
 */
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { beforeAll, describe, expect, it } from 'vitest'

const contractDir = resolve(__dirname, '../layer-contract')
const fixture = JSON.parse(readFileSync(join(contractDir, 'fixture.json'), 'utf8'))

type Json = null | boolean | number | string | Json[] | { [key: string]: Json }

/** Flattens nested objects to dotted keys; arrays are values, as in collect.mjs. */
function flatten (value: Json, prefix = '', out: Record<string, Json> = {}): Record<string, Json> {
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    for (const [key, child] of Object.entries(value)) {
      flatten(child, prefix ? `${prefix}.${key}` : key, out)
    }
  } else if (prefix) {
    out[prefix] = value
  }
  return out
}

/**
 * The current values of the keys the fixture lists, so a mismatch shows as a readable diff.
 * A fixture key is either a key of `current` itself, or a dotted path into it (whose value may be an object).
 */
function currentValuesOf (expected: Record<string, Json>, current: Json) {
  const flat = flatten(current)
  const lookup = (key: string): Json => {
    if (current && typeof current === 'object' && !Array.isArray(current) && key in current) { return current[key]! }
    if (key in flat) { return flat[key]! }
    const nested = key.split('.').reduce<Json | undefined>(
      (value, part) => (value && typeof value === 'object' && !Array.isArray(value) ? value[part] : undefined), current)
    return nested === undefined ? '<missing>' : nested
  }
  return Object.fromEntries(Object.keys(expected).map(key => [key, lookup(key)]))
}

function collect (...args: string[]) {
  const dir = mkdtempSync(join(tmpdir(), 'layer-contract-test-'))
  try {
    const out = join(dir, 'snapshot.json')
    execFileSync(process.execPath, [join(contractDir, 'collect.mjs'), ...args, `--out=${out}`], {
      cwd: resolve(__dirname, '../..'),
      env: { ...process.env, TMPDIR: dir },
      stdio: 'pipe'
    })
    return JSON.parse(readFileSync(out, 'utf8'))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
}

let snapshot: Record<string, any>
let runtimeDefaults: Record<string, Json>

beforeAll(() => {
  snapshot = collect()
  runtimeDefaults = collect('--env=empty').runtimeConfigPublic
}, 180_000)

describe('what strr-base-web gets from the core layer (REGBACKLOG-465)', () => {
  it('runs the local plugins in the same order', () => {
    const current = snapshot.plugins
      .filter((p: { local: boolean }) => p.local)
      .map((p: { src: string, mode: string }) => `${p.src.split('/').pop()} (${p.mode})`)
      .filter((p: string) => fixture.pluginOrder.includes(p))
    expect(current).toEqual(fixture.pluginOrder)
  })

  it('runs the local global middleware in the same order', () => {
    const current = snapshot.middleware
      .filter((m: { local: boolean, global: boolean }) => m.local && m.global)
      .map((m: { name: string }) => m.name)
      .filter((name: string) => fixture.globalMiddlewareOrder.includes(name))
    expect(current).toEqual(fixture.globalMiddlewareOrder)
  })

  it('keeps the named middleware and layouts', () => {
    const named = snapshot.middleware.filter((m: { global: boolean }) => !m.global).map((m: { name: string }) => m.name)
    expect(fixture.namedMiddleware.filter((name: string) => !named.includes(name))).toEqual([])
    expect(fixture.layouts.filter((name: string) => !(name in snapshot.layouts))).toEqual([])
  })

  it('uses the same root and error components', () => {
    expect(snapshot.rootComponent.split('/').pop()).toBe(fixture.rootComponent)
    expect(snapshot.errorComponent).toMatch(/^<layer>\//)
    expect(snapshot.errorComponent.split('/').pop()).toBe(fixture.errorComponent)
  })

  it('still registers every component the layer provided', () => {
    const current = Object.fromEntries(Object.keys(fixture.components).map((name) => {
      const component = snapshot.components[name]
      return [name, component ? { mode: component.mode, global: component.global } : '<missing>']
    }))
    expect(current).toEqual(fixture.components)
  })

  it('still auto-imports every composable, store, util, enum and type the layer provided', () => {
    expect(fixture.imports.filter((name: string) => !(name in snapshot.imports))).toEqual([])
  })

  it('merges the nuxt config to the same settings', () => {
    expect(currentValuesOf(fixture.configSettings, snapshot.configSettings)).toEqual(fixture.configSettings)
  })

  it('reads runtime config from the same env vars', () => {
    const fromEnv = Object.fromEntries(Object.entries(fixture.configSettings)
      .filter(([key]) => key.startsWith('runtimeConfig.public.')))
    expect(currentValuesOf(fromEnv, snapshot.configSettings)).toEqual(fromEnv)
  })

  it('uses the same runtime config defaults when the env vars are empty', () => {
    expect(currentValuesOf(flatten(fixture.runtimeConfigDefaults), runtimeDefaults))
      .toEqual(flatten(fixture.runtimeConfigDefaults))
  })

  it('loads the same global CSS', () => {
    expect(currentValuesOf(fixture.cssFiles, snapshot.cssFiles)).toEqual(fixture.cssFiles)
  })

  it('merges the app config to the same values', () => {
    expect(currentValuesOf(fixture.appConfig, snapshot.appConfig)).toEqual(fixture.appConfig)
  })

  it.each(Object.keys(fixture.i18nMessages))('resolves the layer\'s %s messages to the same text', (locale) => {
    const expected = fixture.i18nMessages[locale]
    expect(currentValuesOf(expected, snapshot.i18nMessages[locale])).toEqual(expected)
  })

  it('resolves the Tailwind theme to the same values', () => {
    expect(snapshot.tailwindTheme).not.toBeNull()
    expect(currentValuesOf(fixture.tailwindTheme, snapshot.tailwindTheme)).toEqual(fixture.tailwindTheme)
  })

  it('serves the same public files (fonts, logos, favicon)', () => {
    expect(currentValuesOf(fixture.publicAssets, snapshot.publicAssets)).toEqual(fixture.publicAssets)
  })
})
