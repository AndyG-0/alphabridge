import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

/** Stamp public/sw.js with this build's id and the list of emitted assets so the offline shell is precached and versioned. */
function serviceWorkerManifest(): Plugin {
  let files: string[] = []
  let outDir = 'dist'
  return {
    name: 'sw-precache',
    apply: 'build',
    configResolved: (c) => {
      outDir = c.build.outDir
    },
    writeBundle(_o, bundle) {
      files = Object.keys(bundle)
        .filter((f) => /\.(js|css)$/.test(f))
        .map((f) => `/${f}`)
    },
    closeBundle() {
      const path = join(outDir, 'sw.js')
      const list = ['/', '/offline.html', '/icon.svg', '/icon-maskable.svg', '/manifest.json', '/theme-init.js', ...files]
      const src = readFileSync(path, 'utf8')
        .replace('__BUILD_ID__', Date.now().toString(36))
        .replace(/\/\*PRECACHE_START\*\/[\s\S]*?\/\*PRECACHE_END\*\//, JSON.stringify(list))
      writeFileSync(path, src)
    },
  }
}

// Build identity for the About card: the image build passes APP_VERSION/GIT_SHA/RELEASE_CHANNEL; a checkout uses package.json.
const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string }
const appDefine = {
  __APP_VERSION__: JSON.stringify(process.env.APP_VERSION || pkg.version),
  __APP_COMMIT__: JSON.stringify(process.env.GIT_SHA ?? ''),
  __APP_CHANNEL__: JSON.stringify(process.env.RELEASE_CHANNEL || 'dev'),
}

export default defineConfig({
  define: appDefine,
  plugins: [react(), tailwindcss(), serviceWorkerManifest()],
  // Pinned + strictPort: drifting to another port changes the origin, which drops the per-origin
  // token in localStorage, and the resulting 401s trip the backend's auth lockout (429s everywhere).
  server: {
    port: Number(process.env.VITE_PORT ?? 5419),
    strictPort: true,
    proxy: { '/api': `http://localhost:${process.env.API_PORT ?? 5001}` },
  },
})
