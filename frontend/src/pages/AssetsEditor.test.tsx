import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { server } from '../test/setup'
import AssetsEditor from './AssetsEditor'

const kinds = {
  PRIMARY_HOME: { label: 'Primary home', appreciation: 0.03, selling_cost_pct: 0.06, upkeep_pct: 0.01 },
  VACATION_HOME: { label: 'Vacation home', appreciation: 0.03, selling_cost_pct: 0.06, upkeep_pct: 0.01 },
  RENTAL: { label: 'Rental', appreciation: 0.03, selling_cost_pct: 0.06, upkeep_pct: 0 },
  LAND: { label: 'Land', appreciation: 0.03, selling_cost_pct: 0.08, upkeep_pct: 0 },
  VEHICLE: { label: 'Vehicle', appreciation: -0.15, selling_cost_pct: 0, upkeep_pct: 0 },
  BUSINESS: { label: 'Business', appreciation: 0, selling_cost_pct: 0.05, upkeep_pct: 0 },
  OTHER: { label: 'Other', appreciation: 0, selling_cost_pct: 0.05, upkeep_pct: 0 },
}
const home = {
  id: 1,
  name: 'Home',
  kind: 'PRIMARY_HOME',
  value: 500000,
  as_of: '2026-11-01',
  owner: 'JOINT',
  appreciation: 0.03,
  cost_basis: 0,
  upkeep_pct: 0.01,
  selling_cost_pct: 0.06,
  liability_id: 4,
  sale_year: 2045,
  loan_balance: 200000,
  equity: 300000,
  sale: {
    sale_year: 2045,
    years_from_now: 19,
    sale_price: 620000,
    selling_costs: 37200,
    loan_payoff: 40000,
    cost_basis: 300000,
    gain: 100000,
    exclusion: 300000,
    taxable_gain: 0,
    tax: 0,
    net_proceeds: 542800,
    net_proceeds_nominal: 900000,
  },
}
const overview = (assets: unknown[]) => ({
  assets,
  total_value: 500000,
  total_equity: 300000,
  by_kind: {},
  by_owner: {},
  defaults: { kinds, verified: false, notes: '' },
  inflation: 0.025,
})
const act = async (fn: () => Promise<unknown>) => {
  await fn()
}

describe('AssetsEditor', () => {
  it('lists assets with their planned sale', async () => {
    server.use(
      http.get('*/api/assets', () => HttpResponse.json(overview([home]))),
      http.get('*/api/liabilities', () => HttpResponse.json([])),
    )
    render(<AssetsEditor act={act} />)
    expect(await screen.findByText('sell 2045')).toBeInTheDocument()
    expect(screen.getByText(/Sell in 2045/)).toBeInTheDocument()
    expect(screen.getByText('$542,800')).toBeInTheDocument()
  })

  it('shows kind defaults and sends empty rates as null', async () => {
    let body: Record<string, unknown> = {}
    server.use(
      http.get('*/api/assets', () => HttpResponse.json(overview([]))),
      http.get('*/api/liabilities', () => HttpResponse.json([{ id: 4, name: 'Mortgage', balance: 200000 }])),
      http.post('*/api/assets', async ({ request }) => {
        body = (await request.json()) as typeof body
        return HttpResponse.json({ ...home, id: 2 }, { status: 201 })
      }),
    )
    render(<AssetsEditor act={act} />)
    expect(await screen.findByText('No assets entered.')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Kind'), 'VEHICLE')
    expect(screen.getByLabelText('Growth (%/yr)')).toHaveAttribute('placeholder', '-15')
    await userEvent.type(screen.getByLabelText('Name'), 'Truck')
    await userEvent.type(screen.getByLabelText('Value today ($)'), '30000')
    await userEvent.type(screen.getByLabelText('Selling costs (% of price)'), '2')
    await userEvent.selectOptions(screen.getByLabelText('Linked loan'), '4')
    await userEvent.click(screen.getByRole('button', { name: 'Add asset' }))
    expect(body).toMatchObject({ name: 'Truck', kind: 'VEHICLE', value: 30000, appreciation: null, selling_cost_pct: 0.02, liability_id: 4 })
  })
})
