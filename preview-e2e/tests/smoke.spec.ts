import { expect, test, type Page } from '@playwright/test'

// The fixed demo token from .preview/preview.toml (`login`). Demo previews hold only fictional data.
const TOKEN = 'alphabridge-preview-demo-access-token'

// The preview keeps its data between commits and this suite runs after every deploy, so tests never count rows or
// assume a pristine database: they read the seeded household by name and create what they change with unique names.

async function signedIn(page: Page) {
  await page.addInitScript((t) => localStorage.setItem('ab_token', t), TOKEN)
}

// Expected: previews are plain HTTP on the server's LAN IP, so Chromium ignores nginx's COOP header and says so.
// Nothing else is excused: any CSP violation (they surface as console errors) fails the page tests.
const KNOWN_CONSOLE_ERRORS = [
  "The Cross-Origin-Opener-Policy header has been ignored, because the URL's origin was untrustworthy",
]

/** Collects uncaught page errors, console errors and failed API calls while a page is open. */
function watchErrors(page: Page) {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`))
  page.on('console', (m) => {
    if (m.type() === 'error' && !KNOWN_CONSOLE_ERRORS.some((k) => m.text().includes(k))) errors.push(`console: ${m.text()}`)
  })
  page.on('response', (r) => {
    if (r.url().includes('/api/') && r.status() >= 400) errors.push(`${r.status()} ${new URL(r.url()).pathname}`)
  })
  return errors
}

test('health reports a preview build', async ({ request }) => {
  const r = await request.get('/api/health')
  expect(r.ok()).toBeTruthy()
  expect(await r.json()).toMatchObject({ status: 'ok', channel: 'preview' })
})

test('the API refuses requests without the token', async ({ request }) => {
  expect((await request.get('/api/portfolio')).status()).toBe(401)
})

test('signing in with the demo token opens the Command Center', async ({ page }) => {
  await page.goto('/')
  const token = page.getByLabel('Access token')
  await expect(token).toBeVisible()
  await token.fill(TOKEN)
  await page.getByRole('button', { name: 'Unlock' }).click()
  await expect(page.getByText(/net worth/i).first()).toBeVisible()
  await expect(page.getByText('Safe Core (401k)')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('Access token')).toHaveCount(0)
})

const PAGES = [
  { path: '/', text: 'Safe Core (401k)' },
  { path: '/plan', text: 'Retirement plan' },
  { path: '/portfolio', text: 'Fidelity NetBenefits 401k' },
  { path: '/research', text: 'Watchlist & theses' },
  { path: '/settings', text: /settings/i },
]

for (const { path, text } of PAGES) {
  test(`${path} renders seeded data with no console errors`, async ({ page }) => {
    await signedIn(page)
    const errors = watchErrors(page)
    await page.goto(path)
    await expect(page.locator('main')).toBeVisible()
    await expect(page.getByText(text).first()).toBeVisible()
    await page.waitForLoadState('networkidle')
    await expect(page.getByText(/^(Loading|Running 5,000)/)).toHaveCount(0, { timeout: 45_000 })
    expect(errors).toEqual([])
  })
}

for (const [saved, system] of [
  ['light', 'dark'],
  ['dark', 'light'],
] as const) {
  test(`the saved ${saved} theme is set before first paint (system prefers ${system})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: system })
    await signedIn(page)
    await page.addInitScript((t) => {
      localStorage.setItem('ab-theme', t)
      const w = window as unknown as { __themeAtBody?: string; __cspViolations: string[] }
      w.__cspViolations = []
      document.addEventListener('securitypolicyviolation', (e) => w.__cspViolations.push(`${e.violatedDirective} ${e.blockedURI}`))
      // <body> can't be painted before it exists, so the theme on <html> at that moment is what the first paint uses
      new MutationObserver((_, obs) => {
        if (document.body) {
          w.__themeAtBody = document.documentElement.dataset.theme ?? '(unset)'
          obs.disconnect()
        }
      }).observe(document, { childList: true, subtree: true })
    }, saved)
    const errors = watchErrors(page)
    await page.goto('/')
    await expect(page.getByText('Safe Core (401k)')).toBeVisible()
    expect(await page.evaluate(() => (window as unknown as { __themeAtBody?: string }).__themeAtBody)).toBe(saved)
    await expect(page.locator('html')).toHaveAttribute('data-theme', saved)
    expect(await page.evaluate(() => (window as unknown as { __cspViolations: string[] }).__cspViolations)).toEqual([])
    expect(errors).toEqual([])
  })
}

test('nav links switch pages', async ({ page }) => {
  await signedIn(page)
  await page.goto('/')
  await page.getByRole('link', { name: 'Portfolio' }).first().click()
  await expect(page).toHaveURL(/\/portfolio$/)
  await page.getByRole('link', { name: 'Plan' }).first().click()
  await expect(page).toHaveURL(/\/plan$/)
})

test('cash optimizer runs on synthetic market data', async ({ request }) => {
  const r = await request.get('/api/planner/cash', { headers: { Authorization: `Bearer ${TOKEN}` } })
  expect(r.ok()).toBeTruthy()
  const body = await r.json()
  expect(JSON.stringify(body)).toContain('Synthetic demo market data')
  expect(body.cash_total).toBeGreaterThan(0)
})

test('watchlist add and remove (unique ticker, synthetic prices)', async ({ page }) => {
  await signedIn(page)
  const errors = watchErrors(page)
  const sym = `E2E${Date.now().toString(36).slice(-5).toUpperCase()}`
  await page.goto('/research')
  await page.getByLabel('Watch ticker').fill(sym)
  await page.getByRole('button', { name: 'Add', exact: true }).first().click()
  const row = page
    .locator('div')
    .filter({ has: page.locator('b', { hasText: sym }) })
    .last()
  await expect(row).toBeVisible()
  await expect(row).toContainText('$') // a synthetic price, not "—"
  await row.getByRole('button', { name: 'Remove' }).click()
  await expect(page.locator('b', { hasText: sym })).toHaveCount(0)
  expect(errors).toEqual([])
})
