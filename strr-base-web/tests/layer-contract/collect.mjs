/**
 * Collects what strr-base-web gets from its Nuxt layer(s), as Nuxt actually resolves it.
 *
 * Used by tests/unit/layer-contract.spec.ts to check that strr-base-web keeps everything
 * @daxiom/nuxt-core-layer-test provides, including if that code is ever moved into strr-base-web.
 *
 * Paths are normalized so the result is the same whether a file lives in the layer package or in
 * strr-base-web itself: every local layer root becomes "<layer>" and node_modules paths become "~/".
 *
 * Usage:
 *   node tests/layer-contract/collect.mjs --out=<file>
 *       write the current snapshot as JSON
 *   node tests/layer-contract/collect.mjs --env=unset --out=<file>
 *       write only the runtime config, with the env vars unset (and no .env file loaded)
 *   node tests/layer-contract/collect.mjs --write-fixture
 *       freeze what the layer provides today into fixture.json (only possible while the layer package is installed)
 */
import { createHash } from 'node:crypto'
import {
  existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync
} from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const LAYER_PACKAGE = '@daxiom/nuxt-core-layer-test'
const here = dirname(fileURLToPath(import.meta.url))
const rootDir = resolve(here, '../..')
const fixturePath = join(here, 'fixture.json')

// load Nuxt's own dependencies through nuxt, since strr-base-web does not declare them
const nuxtRequire = createRequire(createRequire(join(rootDir, 'package.json')).resolve('nuxt/package.json'))
const importFromNuxt = id => import(pathToFileURL(nuxtRequire.resolve(id)).href)
const { loadNuxt, loadNuxtConfig, buildNuxt } = await importFromNuxt('@nuxt/kit')
const { defuFn } = await importFromNuxt('defu')
const { createJiti } = await importFromNuxt('jiti')

const args = new Set(process.argv.slice(2))
const envMode = args.has('--env=unset') ? 'unset' : 'names'
// modules log to stdout, so results go to a file rather than stdout
const outFile = process.argv.find(arg => arg.startsWith('--out='))?.slice('--out='.length)
const writeJson = (file, value) => writeFileSync(file, JSON.stringify(value, null, 2) + '\n')

/** A new scratch directory under node_modules/.cache (git-ignored and private to this checkout). */
function makeWorkDir () {
  const cacheDir = join(rootDir, 'node_modules', '.cache', 'layer-contract')
  mkdirSync(cacheDir, { recursive: true })
  return mkdtempSync(join(cacheDir, 'run-'))
}

// --- environment: make runtime config deterministic -------------------------------------------

/** Every process.env.X read by a local layer's nuxt.config, so we can pin it. */
function envVarsReadBy (configFiles) {
  const names = new Set(['npm_package_name', 'npm_package_version'])
  for (const file of configFiles) {
    for (const match of readFileSync(file, 'utf8').matchAll(/process\.env\.(\w+)/g)) {
      names.add(match[1])
    }
  }
  return [...names].sort((a, b) => a.localeCompare(b))
}

function localLayerRoots () {
  const roots = [realpathSync(rootDir)]
  const layerDir = join(rootDir, 'node_modules', LAYER_PACKAGE)
  if (existsSync(layerDir)) { roots.push(realpathSync(layerDir)) }
  return roots
}

const layerRoots = localLayerRoots()
// the same roots as Nuxt may spell them: real paths, and the layer's symlink in node_modules
const layerRootSpellings = [...new Set([
  ...layerRoots,
  ...(layerRoots[1] ? [join(rootDir, 'node_modules', LAYER_PACKAGE)] : [])
])].sort((a, b) => b.length - a.length)
const pinnedEnv = envVarsReadBy(layerRoots.map(r => join(r, 'nuxt.config.ts')).filter(existsSync))
for (const name of pinnedEnv) {
  // "names" shows which env var feeds each setting; "unset" shows what each setting gets when its env var is missing
  if (envMode === 'names') {
    process.env[name] = `env:${name}`
  } else {
    delete process.env[name]
  }
}

// --- normalization ------------------------------------------------------------------------------

let buildDir = ''

/**
 * Replaces each path up to its last node_modules/ with "~/", so a dependency's file reads the same wherever
 * pnpm stored it (e.g. ".../node_modules/.pnpm/nuxt@4.6.4_x/node_modules/nuxt/dist/a.js" becomes "~/nuxt/dist/a.js").
 * A path starts after the last space or quote before it.
 */
function stripNodeModules (value) {
  const marker = '/node_modules/'
  let out = value
  for (let at = out.lastIndexOf(marker); at !== -1; at = out.lastIndexOf(marker)) {
    const start = Math.max(out.lastIndexOf(' ', at), out.lastIndexOf('\'', at), out.lastIndexOf('"', at)) + 1
    out = out.slice(0, start) + '~/' + out.slice(at + marker.length)
  }
  return out
}

function normalizePath (value) {
  let out = value
  for (const root of layerRootSpellings) {
    out = out.split(root + sep).join('<layer>/').split(root).join('<layer>')
  }
  if (buildDir) { out = out.split(buildDir).join('<build>') }
  return stripNodeModules(out)
}

/** JSON-safe, path-normalized copy of a value. */
function normalize (value, seen = new WeakSet()) {
  if (typeof value === 'string') { return normalizePath(value) }
  if (typeof value === 'function') { return '[function]' }
  if (value === undefined) { return '[undefined]' }
  if (value === null || typeof value !== 'object') { return value }
  if (value instanceof RegExp) { return `[regexp ${value}]` }
  if (seen.has(value)) { return '[circular]' }
  seen.add(value)
  if (Array.isArray(value)) {
    // layers concatenate arrays (e.g. imports.dirs), so the same entry can appear once per layer:
    // keep the first of each, in order, so merging the layer into strr-base-web compares equal
    const items = value.map(v => normalize(v, seen))
    return items.filter((item, i) => items.findIndex(other => JSON.stringify(other) === JSON.stringify(item)) === i)
  }
  const keys = Object.keys(value).sort((a, b) => a.localeCompare(b))
  return Object.fromEntries(keys.map(k => [k, normalize(value[k], seen)]))
}

/** True if the file belongs to strr-base-web or the layer package (not to some other dependency). */
const fromLocalLayer = (file) => {
  const real = existsSync(file) ? realpathSync(file) : file
  const [ownRoot, layerRoot] = layerRoots
  if (layerRoot && real.startsWith(layerRoot + sep)) { return true }
  return real.startsWith(ownRoot + sep) && !real.includes(`${sep}node_modules${sep}`)
}

/** Leaf paths of a plain object; arrays count as leaves, empty objects are skipped. */
function leafPaths (obj, prefix = []) {
  if (obj !== null && typeof obj === 'object' && !Array.isArray(obj) && Object.keys(obj).length === 0) {
    return []
  }
  if (obj === null || typeof obj !== 'object' || Array.isArray(obj)) {
    return prefix.length ? [prefix] : []
  }
  return Object.keys(obj).flatMap(k => leafPaths(obj[k], [...prefix, k]))
}

const getPath = (obj, path) => path.reduce((o, k) => (o == null ? undefined : o[k]), obj)
const sha = file => createHash('sha256').update(readFileSync(file)).digest('hex').slice(0, 16)

function walkFiles (dir, base = dir) {
  if (!existsSync(dir)) { return [] }
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    return statSync(full).isDirectory() ? walkFiles(full, base) : [relative(base, full)]
  })
}

// --- runtime config only (fast path) ------------------------------------------------------------

if (envMode === 'unset') {
  const options = await loadNuxtConfig({ cwd: rootDir, dotenv: false })
  const runtimeConfigPublic = normalize(options.runtimeConfig.public)
  // a setting whose env var is missing resolves to undefined and drops out of the merge: keep it as "[undefined]"
  for (const path of options._layers.flatMap(layer => leafPaths(layer.config.runtimeConfig?.public ?? {}))) {
    if (getPath(runtimeConfigPublic, path) !== undefined) { continue }
    const parent = path.slice(0, -1).reduce((o, k) => (o[k] ??= {}), runtimeConfigPublic)
    parent[path.at(-1)] = '[undefined]'
  }
  writeJson(outFile, { runtimeConfigPublic: normalize(runtimeConfigPublic) }) // normalize again to sort the keys
  process.exit(0)
}

// --- full resolution ----------------------------------------------------------------------------

buildDir = makeWorkDir()
const nuxt = await loadNuxt({
  cwd: rootDir,
  dev: false,
  overrides: { _prepare: true, buildDir, logLevel: 'silent' }
})

let app
let components = []
let tailwindConfig
let imports = []
nuxt.hook('app:resolve', (resolved) => { app = resolved })
nuxt.hook('components:extend', (list) => { components = list })
// called with every auto-import scanned from the layers' composables, utils, stores, etc.
nuxt.hook('imports:extend', (list) => { imports = list })
nuxt.hook('tailwindcss:resolvedConfig', (config) => { tailwindConfig = config })

try {
  await buildNuxt(nuxt)
} finally {
  await nuxt.close()
}

const layers = nuxt.options._layers.map(layer => ({
  root: realpathSync(layer.config.rootDir || layer.cwd),
  srcDir: layer.config.srcDir,
  config: layer.config
}))
const jiti = createJiti(rootDir, { moduleCache: false })

// nuxt config: the merged value of every setting a local layer's nuxt.config sets
// (skipping what Nuxt itself adds to each layer's config, which changes with Nuxt versions)
const nuxtAddedKeys = [
  '_layers', 'rootDir', 'srcDir', '$meta', 'extends', 'experimental', 'typescript', 'serverDir', 'dir',
  'future.multiApp', 'future.typescriptBundlerResolution'
]
const configSettings = {}
for (const layer of layers) {
  for (const path of leafPaths(layer.config)) {
    if (nuxtAddedKeys.some(key => [path[0], path.slice(0, 2).join('.')].includes(key))) { continue }
    configSettings[path.join('.')] = normalize(getPath(nuxt.options, path))
  }
}

// css: which files, plus their content
const cssFiles = Object.fromEntries(nuxt.options.css
  .filter(entry => typeof entry === 'string' && existsSync(entry) && fromLocalLayer(entry))
  .map(entry => [normalizePath(realpathSync(entry)), sha(entry)]))

// app config: merged exactly as Nuxt's generated app.config does (first = highest priority)
globalThis.defineAppConfig = config => config
const appConfigs = await Promise.all(app.configs.map(file => jiti.import(file, { default: true })))
const appConfig = normalize(defuFn(...appConfigs, nuxt.options.appConfig || {}))

// i18n: messages per locale, merged lowest-priority layer first, as @nuxtjs/i18n merges layer locale files
const i18nMessages = Object.fromEntries(await Promise.all(nuxt.options.i18n.locales.map(async (locale) => {
  const files = layers.toReversed()
    .map(layer => join(layer.root, 'i18n', 'locales', locale.file))
    .filter(existsSync)
  const messages = await Promise.all(files.map(file => jiti.import(file, { default: true })))
  // defu gives the first argument priority, so the highest-priority layer goes first
  return [locale.code, normalize(defuFn(...messages.toReversed()))]
})))

// public assets: the file served at each path (highest-priority layer wins)
const publicAssets = {}
for (const layer of layers) {
  const publicDir = join(layer.root, 'public')
  for (const file of walkFiles(publicDir)) {
    publicAssets[file] ??= sha(join(publicDir, file))
  }
}

const snapshot = {
  plugins: app.plugins.map(p => ({ src: normalizePath(p.src), mode: p.mode || 'all', local: fromLocalLayer(p.src) })),
  middleware: app.middleware.map(m => ({
    name: m.name, global: !!m.global, path: normalizePath(m.path), local: fromLocalLayer(m.path)
  })),
  layouts: Object.fromEntries(Object.values(app.layouts).map(l => [l.name, normalizePath(l.file)])),
  rootComponent: normalizePath(app.mainComponent || ''),
  errorComponent: normalizePath(app.errorComponent || ''),
  components: Object.fromEntries(components
    .filter(c => fromLocalLayer(c.filePath))
    .map(c => [c.pascalName, { mode: c.mode, global: !!c.global, path: normalizePath(c.filePath) }])),
  imports: Object.fromEntries(imports
    .filter(i => typeof i.from === 'string' && fromLocalLayer(i.from))
    .map(i => [i.as || i.name, normalizePath(i.from)])),
  configSettings,
  cssFiles,
  appConfig,
  i18nMessages,
  tailwindTheme: tailwindConfig ? normalize(tailwindConfig.theme) : null,
  publicAssets
}

rmSync(buildDir, { recursive: true, force: true })

if (!args.has('--write-fixture')) {
  writeJson(outFile, snapshot)
  process.exit(0)
}

// --- freeze what the layer provides -------------------------------------------------------------

const layerRoot = layerRoots[1]
if (!layerRoot) {
  console.error(`${LAYER_PACKAGE} is not installed: the fixture describes what it provided and cannot be regenerated.`)
  process.exit(1)
}
const fromLayer = file => file.startsWith('<layer>') && existsSync(join(layerRoot, file.replace('<layer>/', '')))
const layerSource = file => !existsSync(join(rootDir, file.replace('<layer>/', ''))) && fromLayer(file)
const pick = (obj, paths) => Object.fromEntries(paths.map(p => [p.join('.'), getPath(obj, p)]))
const loadRaw = file => (existsSync(file) ? jiti.import(file, { default: true }) : {})

const layerAppConfig = await loadRaw(join(layerRoot, 'app', 'app.config.ts'))
const layerMessages = Object.fromEntries(await Promise.all(nuxt.options.i18n.locales.map(
  async locale => [locale.code, await loadRaw(join(layerRoot, 'i18n', 'locales', locale.file))]
)))
const layerTailwind = await loadRaw(join(layerRoot, 'tailwind.config.ts'))
const layerNuxtConfig = layers.find(l => l.root === layerRoot).config

const fixture = {
  $comment: `What ${LAYER_PACKAGE} provides to strr-base-web as a layer. ` +
    'Generated by collect.mjs --write-fixture; do not edit by hand.',
  // the order of every local plugin and global middleware, which must not change
  pluginOrder: snapshot.plugins.filter(p => p.local).map(p => `${p.src.split('/').pop()} (${p.mode})`),
  globalMiddlewareOrder: snapshot.middleware.filter(m => m.local && m.global).map(m => m.name),
  namedMiddleware: snapshot.middleware.filter(m => m.local && !m.global).map(m => m.name),
  layouts: Object.keys(snapshot.layouts),
  rootComponent: snapshot.rootComponent.split('/').pop(),
  errorComponent: snapshot.errorComponent.split('/').pop(),
  // components and auto-imports that came from the layer (not overridden by strr-base-web)
  components: Object.fromEntries(Object.entries(snapshot.components)
    .filter(([, c]) => layerSource(c.path))
    .map(([name, c]) => [name, { mode: c.mode, global: c.global }])),
  imports: Object.keys(snapshot.imports)
    .filter(name => layerSource(snapshot.imports[name]))
    .sort((a, b) => a.localeCompare(b)),
  configSettings: Object.fromEntries(leafPaths(layerNuxtConfig)
    .map(p => p.join('.'))
    .filter(key => key in snapshot.configSettings)
    .map(key => [key, snapshot.configSettings[key]])),
  runtimeConfigDefaults: (await (async () => {
    const { execFileSync } = await import('node:child_process')
    const workDir = makeWorkDir()
    try {
      const out = join(workDir, 'env.json')
      const childArgs = [fileURLToPath(import.meta.url), '--env=unset', `--out=${out}`]
      execFileSync(process.execPath, childArgs, { stdio: 'ignore' })
      return JSON.parse(readFileSync(out, 'utf8')).runtimeConfigPublic
    } finally {
      rmSync(workDir, { recursive: true, force: true })
    }
  })()),
  cssFiles: snapshot.cssFiles,
  appConfig: pick(snapshot.appConfig, leafPaths(normalize(layerAppConfig))),
  i18nMessages: Object.fromEntries(Object.entries(layerMessages)
    .map(([code, messages]) => [code, pick(snapshot.i18nMessages[code], leafPaths(messages))])),
  tailwindTheme: pick(snapshot.tailwindTheme, leafPaths(normalize(layerTailwind.theme?.extend || {}))),
  publicAssets: Object.fromEntries(walkFiles(join(layerRoot, 'public')).map(f => [f, snapshot.publicAssets[f]]))
}

writeJson(fixturePath, fixture)
process.stdout.write(`Wrote ${relative(rootDir, fixturePath)}\n`)
