import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { SyncStatus } from '../api/client'
import { server } from '../test/setup'
import SyncCard from './SyncCard'

const thresholds = { stale_days: 4, unchanged_days: 7, drift_pct: 0.03 }
const link = {
  id: 7,
  external_id: 'NB-1',
  label: 'Fidelity NetBenefits 401(k)',
  display_name: 'Fidelity NetBenefits 401(k)',
  ambiguous: false,
  account_id: null,
  account_name: null,
  account_owner: null,
  liability_id: null,
  liability_name: null,
  mode: 'drift_check',
  import_transactions: true,
  last_balance: 104000,
  balance_date: '2026-12-04T12:00:00',
  balance_changed: '2026-12-04T12:00:00',
  drift_pct: null,
  status: 'skipped',
  message: 'Link this to an account to compare its balance with your imported holdings.',
} as const
const budget = {
  used_24h: 2,
  limit_24h: 12,
  bridge_limit_24h: 24,
  min_interval_minutes: 60,
  syncs_per_day: 4,
  next_allowed: null,
  paused_until: null,
  pause_reason: '',
}
const connected: SyncStatus = {
  connected: true,
  last_sync: null,
  last_status: 'ok: 1 accounts',
  links: [link],
  attention: 0,
  thresholds,
  last_sync_by: '',
  instance: 'homelab',
  next_scheduled: '2026-12-06T19:23:00+00:00',
  budget,
}

describe('SyncCard', () => {
  it('connects with a setup token', async () => {
    let sent = ''
    server.use(
      http.get('*/api/simplefin', () => HttpResponse.json({ ...connected, connected: false, links: [] })),
      http.get('*/api/portfolio', () => HttpResponse.json({ accounts: [] })),
      http.post('*/api/simplefin/connect', async ({ request }) => {
        sent = ((await request.json()) as { setup_token: string }).setup_token
        return HttpResponse.json(connected, { status: 201 })
      }),
    )
    render(<SyncCard />)
    await userEvent.type(await screen.findByLabelText('Setup token'), 'aHR0cHM6Ly9icmlkZ2U=')
    await userEvent.click(screen.getByRole('button', { name: 'Connect' }))
    expect(await screen.findByText(/Connected\. Run a sync/)).toBeInTheDocument()
    expect(sent).toBe('aHR0cHM6Ly9icmlkZ2U=')
  })

  it('links an account to an existing one and shows the status message', async () => {
    let patched: unknown = null
    server.use(
      http.get('*/api/simplefin', () => HttpResponse.json(connected)),
      http.get('*/api/portfolio', () => HttpResponse.json({ accounts: [{ id: 3, name: 'My 401k' }] })),
      http.patch('*/api/simplefin/links/7', async ({ request }) => {
        patched = await request.json()
        return HttpResponse.json({ ...link, account_id: 3, status: 'new' })
      }),
    )
    render(<SyncCard />)
    expect(await screen.findByText(/Link this to an account/)).toBeInTheDocument()
    await screen.findByRole('option', { name: 'My 401k (Mine)' })
    await userEvent.selectOptions(screen.getByLabelText('Account for Fidelity NetBenefits 401(k)'), '3')
    await vi.waitFor(() => expect(patched).toEqual({ account_id: 3 }))
  })

  it('reports sync results and accounts needing attention', async () => {
    server.use(
      http.get('*/api/simplefin', () => HttpResponse.json(connected)),
      http.get('*/api/portfolio', () => HttpResponse.json({ accounts: [] })),
      http.post('*/api/simplefin/sync', () =>
        HttpResponse.json({ rows: 1, warnings: [], transactions: { added: 4, duplicates: 0 }, attention: [{ ...link, status: 'stale' }] }),
      ),
    )
    render(<SyncCard />)
    await userEvent.click(await screen.findByRole('button', { name: 'Sync now' }))
    expect(await screen.findByText(/4 new transactions, 1 account\(s\) need attention/)).toBeInTheDocument()
  })

  it('shows the schedule and budget, and blocks Sync now while paused', async () => {
    const later = new Date(Date.now() + 3600_000).toISOString().replace('Z', '')
    server.use(
      http.get('*/api/simplefin', () =>
        HttpResponse.json({
          ...connected,
          next_scheduled: null,
          last_sync_by: 'laptop',
          last_sync: '2026-12-06T13:00:00',
          budget: { ...budget, paused_until: later, next_allowed: later, pause_reason: 'SimpleFIN warned about its request limit' },
        }),
      ),
      http.get('*/api/portfolio', () => HttpResponse.json({ accounts: [] })),
    )
    render(<SyncCard />)
    expect(await screen.findByText(/Automatic sync is off on this instance \(homelab\)/)).toBeInTheDocument()
    expect(screen.getByText(/2 of 12 requests used/)).toBeInTheDocument()
    expect(screen.getByText(/by laptop/)).toBeInTheDocument()
    expect(screen.getByText(/Paused until .*request limit/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sync now' })).toBeDisabled()
  })

  it('says when the next automatic sync runs', async () => {
    server.use(
      http.get('*/api/simplefin', () => HttpResponse.json(connected)),
      http.get('*/api/portfolio', () => HttpResponse.json({ accounts: [] })),
    )
    render(<SyncCard />)
    expect(await screen.findByText(/Syncs automatically 4× a day; next/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sync now' })).toBeEnabled()
  })

  it('names same-named accounts by owner and points to Portfolio to set it', async () => {
    const twin = (id: number, ext: string, display_name: string, ambiguous: boolean) => ({
      ...link,
      id,
      external_id: ext,
      label: 'Ally Bank Savings',
      display_name,
      ambiguous,
      mode: 'cash' as const,
      status: 'ok' as const,
      message: '',
    })
    server.use(
      http.get('*/api/simplefin', () =>
        HttpResponse.json({
          ...connected,
          links: [
            twin(1, 'ACT-1111', 'Ally Bank Savings (Andy) · ending 1111', true),
            twin(2, 'ACT-2222', 'Ally Bank Savings (Andy) · ending 2222', true),
            twin(3, 'ACT-3333', 'Ally Bank Checking (Sam)', false),
          ],
        }),
      ),
      http.get('*/api/profile', () => HttpResponse.json({ name: 'Andy', spouse_name: 'Sam', spouse_age: 50 })),
      http.get('*/api/portfolio', () =>
        HttpResponse.json({
          accounts: [
            { id: 5, name: 'Fidelity 401k', owner: 'SELF' },
            { id: 6, name: 'Fidelity 401k', owner: 'SPOUSE' },
          ],
        }),
      ),
    )
    render(
      <MemoryRouter>
        <SyncCard />
      </MemoryRouter>,
    )
    expect(await screen.findByText('Ally Bank Savings (Andy) · ending 1111')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Portfolio' })).toHaveLength(2) // only the two that still read alike
    expect(screen.queryByLabelText(/Whose/)).not.toBeInTheDocument()
    expect(await screen.findAllByRole('option', { name: "Fidelity 401k (Sam's)" })).toHaveLength(3)
    expect(screen.getAllByRole('option', { name: 'Fidelity 401k (Mine)' })).toHaveLength(3)
  })

  it('picks or creates the debt a card syncs into', async () => {
    let patched: unknown = null
    const card = {
      ...link,
      id: 9,
      external_id: 'CARD-1',
      label: 'Chase Visa 4321',
      display_name: 'Chase Visa 4321',
      mode: 'liability' as const,
      last_balance: -1234,
    }
    server.use(
      http.get('*/api/simplefin', () => HttpResponse.json({ ...connected, links: [card] })),
      http.get('*/api/portfolio', () => HttpResponse.json({ accounts: [] })),
      http.get('*/api/liabilities', () => HttpResponse.json([{ id: 4, name: 'Mortgage', kind: 'MORTGAGE', balance: 1, apr: 0, monthly_payment: 0 }])),
      http.patch('*/api/simplefin/links/9', async ({ request }) => {
        patched = await request.json()
        return HttpResponse.json({ ...card, liability_id: 11, liability_name: 'Chase Visa 4321' })
      }),
    )
    render(<SyncCard />)
    const pick = await screen.findByLabelText('Debt for Chase Visa 4321')
    expect(screen.queryByLabelText('Account for Chase Visa 4321')).not.toBeInTheDocument()
    await screen.findByRole('option', { name: 'Mortgage' })
    await userEvent.selectOptions(pick, 'new')
    await vi.waitFor(() => expect(patched).toEqual({ liability_id: 'new' }))
  })
})
