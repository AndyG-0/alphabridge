import { render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { server } from '../test/setup'
import AboutCard from './AboutCard'

const health = (version: string, commit: string) =>
  http.get('*/api/health', () => HttpResponse.json({ status: 'ok', version, channel: 'stable', commit, build_date: '' }))

describe('AboutCard', () => {
  it('shows both builds and no warning when they match', async () => {
    server.use(health('9.9.9', 'abcdef1234567'))
    render(<AboutCard />)
    expect(await screen.findByText('9.9.9 · stable · abcdef1')).toBeInTheDocument()
    expect(screen.getByText('9.9.9 · test · abcdef1')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('warns when the server runs another version', async () => {
    server.use(health('10.0.0', 'fff0000'))
    render(<AboutCard />)
    expect(await screen.findByRole('status')).toHaveTextContent(/different versions/)
  })
})
