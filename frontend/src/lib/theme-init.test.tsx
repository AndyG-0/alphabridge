import { afterEach, describe, expect, it, vi } from 'vitest'
import indexHtml from '../../index.html?raw'
import themeInit from '../../public/theme-init.js?raw'
import swSource from '../../public/sw.js?raw'

// The production CSP is script-src 'self' (frontend/nginx.conf): any inline script in index.html is blocked there.
describe('index.html under the CSP', () => {
  const doc = new DOMParser().parseFromString(indexHtml, 'text/html')

  it('has no inline scripts', () => {
    const inline = [...doc.querySelectorAll('script')].filter((s) => !s.getAttribute('src'))
    expect(inline.map((s) => s.outerHTML)).toEqual([])
  })

  it('loads theme-init.js as a classic blocking script in the head, before the app', () => {
    const scripts = [...doc.querySelectorAll('script')]
    const init = doc.head.querySelector('script[src="/theme-init.js"]')
    expect(init).not.toBeNull()
    // not module/defer/async: it must run while the head is parsed, before anything is painted
    expect(init?.hasAttribute('type') || init?.hasAttribute('defer') || init?.hasAttribute('async')).toBe(false)
    expect(scripts.indexOf(init as HTMLScriptElement)).toBe(0)
  })

  it('precaches theme-init.js for the offline shell', () => {
    expect(swSource).toContain("'/theme-init.js'")
  })
})

describe('theme-init.js', () => {
  const run = () => new Function(themeInit)()
  const media = (light: boolean) => vi.stubGlobal('matchMedia', (q: string) => ({ matches: light && q.includes('light') }) as MediaQueryList)

  afterEach(() => {
    localStorage.clear()
    delete document.documentElement.dataset.theme
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it.each(['light', 'dark'])('applies the saved %s theme over the system preference', (saved) => {
    media(saved === 'dark')
    localStorage.setItem('ab-theme', saved)
    run()
    expect(document.documentElement.dataset.theme).toBe(saved)
  })

  it('falls back to the system preference when nothing valid is saved', () => {
    localStorage.setItem('ab-theme', 'purple')
    media(true)
    run()
    expect(document.documentElement.dataset.theme).toBe('light')
    media(false)
    run()
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('defaults to dark when storage throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    run()
    expect(document.documentElement.dataset.theme).toBe('dark')
  })
})
