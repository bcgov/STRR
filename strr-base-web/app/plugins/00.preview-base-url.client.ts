// Each Firebase PR preview has its own URL, but the build uses the localhost default.
const previewOrigin = /^https:\/\/strr-(?:examiner|hosts|platform|strata-hotel)-dev--pr-\d+-[a-z0-9]+\.web\.app$/

export default defineNuxtPlugin(() => {
  const config = useRuntimeConfig().public
  const { origin } = window.location
  if (config.baseUrl === 'http://localhost:3000/' && previewOrigin.test(origin)) {
    config.baseUrl = `${origin}/`
  }
})
