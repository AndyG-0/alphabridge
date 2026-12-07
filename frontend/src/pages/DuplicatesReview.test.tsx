import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import type { SpendingDuplicates } from '../api/client'
import { server } from '../test/setup'
import DuplicatesReview from './DuplicatesReview'

const csv = { id: 1, date: '2026-10-03', description: 'TARGET 00012', amount: -15, account: 'Chase', source: 'file' } as const
const sf = { id: 2, date: '2026-10-03', description: 'Starbucks', amount: -15, account: 'Chase Checking', source: 'simplefin' } as const
const amzn = { id: 4, date: '2026-10-04', description: 'Amazon Marketplace', amount: -42.17, account: 'Chase Checking', source: 'simplefin' } as const
const body: SpendingDuplicates = {
  pairs: [
    { id: 2, state: 'suspect', reason: 'same amount, 0 day(s) apart, descriptions 0% alike', transaction: sf, original: csv },
    { id: 4, state: 'auto', reason: 'same amount, 1 day(s) apart, descriptions 50% alike', transaction: amzn, original: { ...amzn, id: 3, source: 'file' } },
  ],
  suspect_count: 1,
  suspect_spend: 15,
  hidden_count: 1,
  rules: { window_days: 3, auto_window_days: 2, auto_similarity: 0.5 },
}

describe('DuplicatesReview', () => {
  it('lets the user merge a suspect and restore an automatic match', async () => {
    const sent: unknown[] = []
    const onChange = vi.fn()
    server.use(
      http.get('*/api/spending/duplicates', () => HttpResponse.json(body)),
      http.post('*/api/spending/duplicates/:id', async ({ request, params }) => {
        sent.push([params.id, await request.json()])
        return HttpResponse.json({})
      }),
    )
    render(<DuplicatesReview onChange={onChange} />)
    expect(await screen.findByText(/1 possible duplicate \(\$15\.00 counted twice/)).toBeInTheDocument()
    expect(screen.getByText('TARGET 00012')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Same purchase: Starbucks' }))
    await userEvent.click(screen.getByRole('button', { name: /1 duplicate left out of spending/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Restore Amazon Marketplace' }))
    await vi.waitFor(() =>
      expect(sent).toEqual([
        ['2', { action: 'merge' }],
        ['4', { action: 'keep' }],
      ]),
    )
    expect(onChange).toHaveBeenCalledTimes(2)
  })

  it('renders nothing when there are no duplicates', async () => {
    let called = false
    server.use(
      http.get('*/api/spending/duplicates', () => {
        called = true
        return HttpResponse.json({ ...body, pairs: [], suspect_count: 0, hidden_count: 0 })
      }),
    )
    const { container } = render(<DuplicatesReview onChange={() => {}} />)
    await vi.waitFor(() => expect(called).toBe(true))
    expect(container).toBeEmptyDOMElement()
  })
})
