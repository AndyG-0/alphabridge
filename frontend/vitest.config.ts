import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify('9.9.9'), __APP_COMMIT__: JSON.stringify('abcdef1234567'), __APP_CHANNEL__: JSON.stringify('test') },
  plugins: [react()],
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    globals: true,
    exclude: ['e2e/**', 'node_modules/**'],
    css: false,
    coverage: {
      provider: 'v8',
      include: ['src/**'],
      exclude: ['src/test/**', 'src/**/*.test.tsx', 'src/main.tsx'],
      reporter: ['text-summary', 'lcov'],
      thresholds: { lines: 30, statements: 30, branches: 25 },
    },
  },
})
