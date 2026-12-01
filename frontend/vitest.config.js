import { defineConfig } from 'vitest/config'

export default defineConfig({
  test: {
    environment: 'jsdom',
    pool: 'threads',
    maxWorkers: 4,
    isolate: true,
    exclude: ['tests/**', 'node_modules/**'],
    testTimeout: 10000,
    hookTimeout: 10000,
  },
})
