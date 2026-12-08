import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { server } from '../test/setup'
import SpendingCard from './SpendingCard'

const actuals = {
  measured_monthly_avg: 1660,
  plan_monthly: 1500,
  difference: 160,
  difference_pct: 0.1,
  months_used: ['2026-08', '2026-09'],
  by_category_monthly_avg: { housing: 1500 },
  uncategorized_count: 1,
  lifestyle_creep: { flag: true, reason: 'up 12% vs baseline', recent_avg: 1, baseline_avg: 1, change: 0.12 },
  note: 'n',
}

describe('SpendingCard', () => {
  it('shows measured vs plan, the creep flag, and requires a click to apply to plan', async () => {
    let applied = 0
    server.use(
      http.get('*/api/spending/actuals', () => HttpResponse.json(actuals)),
      http.get('*/api/spending/transactions', () =>
        HttpResponse.json({
          categories: ['food'],
          transactions: [{ id: 3, date: '2026-09-06', description: 'MYSTERY', amount: -40, category: '', suggested_category: 'food' }],
        }),
      ),
      http.post('*/api/spending/apply-to-plan', () => {
        applied += 1
        return HttpResponse.json({})
      }),
    )
    render(<SpendingCard />)
    expect(await screen.findByText(/Lifestyle creep/)).toBeInTheDocument()
    expect(screen.getByText(/1 uncategorized/)).toBeInTheDocument()
    expect(applied).toBe(0)
    await userEvent.click(screen.getByRole('button', { name: 'Use measured spend in plan' }))
    expect(applied).toBe(1)
  })

  it('lists recurring charges and income with their flags and the savings rate', async () => {
    const item = (o: object) => ({
      description: 'X',
      account: 'Chk',
      category: '',
      interval_days: 30,
      count: 4,
      typical_amount: 10,
      last_amount: 10,
      previous_typical: 10,
      changed_on: '2026-08-01',
      first_date: '2026-08-01',
      last_date: '2026-11-01',
      next_expected: '2026-12-01',
      days_overdue: 0,
      annualized: 120,
      monthly: 10,
      status: 'active',
      kind: 'charge',
      cadence: 'monthly',
      flags: { new: false, price_increase: false, missed_income: false },
      ...o,
    })
    server.use(
      http.get('*/api/spending/actuals', () => HttpResponse.json({ ...actuals, months_used: [] })),
      http.get('*/api/spending/transactions', () => HttpResponse.json({ categories: [], transactions: [] })),
      http.get('*/api/spending/recurring', () =>
        HttpResponse.json({
          items: [
            item({ payee: 'streamco', last_amount: 13, previous_typical: 10, flags: { new: false, price_increase: true, missed_income: false } }),
            item({
              payee: 'acme payroll',
              kind: 'income',
              cadence: 'biweekly',
              status: 'late',
              days_overdue: 9,
              flags: { new: false, price_increase: false, missed_income: true },
            }),
            item({ payee: 'old gym', status: 'ended' }),
          ],
          totals: { charges_monthly: 13, charges_annual: 156, income_monthly: 5200, count_charges: 1, count_income: 1 },
          flags: { new: [], price_increase: ['streamco'], missed_income: ['acme payroll'] },
          savings: {
            months: ['2026-09', '2026-10', '2026-11'],
            income_monthly_avg: 10000,
            spend_monthly_avg: 4000,
            saved_monthly_avg: 6000,
            savings_rate: 0.6,
            plan_monthly_contribution: 2000,
            note: 'Income seen in linked accounts only.',
          },
          transactions_considered: 40,
        }),
      ),
    )
    render(<SpendingCard />)
    expect(await screen.findByText('Recurring & income')).toBeInTheDocument()
    expect(screen.getByText('up from $10.00')).toBeInTheDocument()
    expect(screen.getByText('9 days late')).toBeInTheDocument()
    expect(screen.getByText(/60% of income seen/)).toBeInTheDocument()
    expect(screen.queryByText(/old gym/)).not.toBeInTheDocument()
  })
})
