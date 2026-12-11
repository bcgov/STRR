import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  cacheDir: 'node_modules/.vite',
  plugins: [
    vue(),
    {
      // as Nuxt does at build time: unit tests run as the client would (ssr is off)
      name: 'nuxt-import-meta-client',
      transform (code) {
        if (!/import\.meta\.(client|server)\b/.test(code)) { return }
        return code.replace(/import\.meta\.client\b/g, 'true').replace(/import\.meta\.server\b/g, 'false')
      }
    }
  ],
  resolve: {
    alias: {
      'bun:test': fileURLToPath(new URL('./vitest.config.ts', import.meta.url)),
      zod: fileURLToPath(new URL('./node_modules/zod/index.cjs', import.meta.url)),
      '#imports': fileURLToPath(new URL('./tests/unit/helpers/nuxt-imports.ts', import.meta.url)),
      '~': fileURLToPath(new URL('./app', import.meta.url)),
      '@': fileURLToPath(new URL('./app', import.meta.url))
    }
  },
  test: {
    pool: 'threads',
    dir: 'tests/unit',
    globals: true,
    environment: 'happy-dom',
    server: {
      deps: {
        // the core layer ships TypeScript source; transform it so tests/unit/helpers/layer.ts can import it
        inline: [/@daxiom\/nuxt-core-layer-test/]
      }
    }
  }
})
