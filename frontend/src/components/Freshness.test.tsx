import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import type { AccountFreshness } from '../api/client'
import { FreshnessBadge, FreshnessList } from './Freshness'

const row = (over: Partial<AccountFreshness>): AccountFreshness => ({
  account_id: 1,
  account_name: '401k',
  owner: 'SELF',
  institution: 'Fidelity NetBenefits (401k)',
  account_class: 'plan',
  cadence_days: 30,
  value: 1000,
  source: 'file',
  status: 'fresh',
  reason: 'ok',
  as_of: '2026-10-30T00:00:00',
  age_days: 1,
  positions_as_of: null,
  drift_pct: null,
  link_id: null,
  login_url: 'https://nb.fidelity.com/',
  export_steps: [],
  ...over,
})

describe('Freshness', () => {
  it('labels the source and age', () => {
    render(<FreshnessBadge f={row({ source: 'file+simplefin', age_days: 0 })} />)
    expect(screen.getByText('File · SimpleFIN-checked · today')).toBeInTheDocument()
  })

  it('lists only accounts that need attention, with the right next step', () => {
    const accounts = [
      row({ account_id: 1, account_name: 'Synced savings', source: 'simplefin' }),
      row({ account_id: 2, account_name: 'Old brokerage', status: 'stale', age_days: 91 }),
      row({ account_id: 3, account_name: 'Checking', status: 'reconnect', source: 'simplefin' }),
    ]
    render(
      <MemoryRouter>
        <FreshnessList report={{ accounts, counts: {}, attention: 2 }} />
      </MemoryRouter>,
    )
    expect(screen.queryByText('Synced savings')).not.toBeInTheDocument()
    expect(screen.getByText('File · 91d ago · stale')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Log in to export' })).toHaveAttribute('href', 'https://nb.fidelity.com/')
    expect(screen.getByRole('link', { name: 'Sync settings' })).toHaveAttribute('href', '/settings')
  })

  it('says so when everything is current', () => {
    render(<FreshnessList report={{ accounts: [row({})], counts: { fresh: 1 }, attention: 0 }} />)
    expect(screen.getByText('Every account is up to date.')).toBeInTheDocument()
  })
})
