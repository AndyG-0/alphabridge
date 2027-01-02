import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { server } from '../test/setup'
import Settings from './Settings'

describe('Settings', () => {
  it('syncs loaded profile and LLM settings and clears API key on reload', async () => {
    let llmState = {
      provider: 'anthropic',
      fast_model: 'fast-v1',
      reasoning_model: 'reason-v1',
      api_base: '',
      token_budget: 0,
      api_key_set: true,
      providers: ['anthropic', 'openai'],
    }
    server.use(
      http.get('*/api/settings/llm', () => HttpResponse.json(llmState)),
      http.put('*/api/settings/llm', async ({ request }) => {
        const body = (await request.json()) as { fast_model: string }
        llmState = { ...llmState, fast_model: body.fast_model }
        return HttpResponse.json(llmState)
      }),
      http.get('*/api/profile', () => HttpResponse.json({ target_retirement_age: 58, birth_date: '1980-01-01' })),
      http.all('*/api/*', () => HttpResponse.json({ error: 'unused in test' }, { status: 503 })),
    )

    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <Settings />
      </MemoryRouter>,
    )

    expect(await screen.findByDisplayValue('58')).toBeInTheDocument()
    const llmCard = screen.getByText('LLM router').closest('section')!
    expect(await within(llmCard).findByDisplayValue('fast-v1')).toBeInTheDocument()
    const keyInput = within(llmCard).getByLabelText(/API key/)
    await user.type(keyInput, 'sk-new-secret')
    const fastInput = within(llmCard).getByLabelText('Fast model (extraction)')
    await user.clear(fastInput)
    await user.type(fastInput, 'fast-v2')
    await user.click(within(llmCard).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(keyInput).toHaveValue(''))
    expect(within(llmCard).getByDisplayValue('fast-v2')).toBeInTheDocument()
  })

  it('syncs loaded alert settings and preserves discord webhook on reload', async () => {
    let notifState = { discord_configured: true, smtp_host: 'smtp.old.test', smtp_user: 'user@test', smtp_to: 'to@test' }
    server.use(
      http.get('*/api/settings/notifications', () => HttpResponse.json(notifState)),
      http.put('*/api/settings/notifications', async ({ request }) => {
        const body = (await request.json()) as { smtp_host: string }
        // the server normalizes the host, so the value in the field only changes once the reload syncs
        notifState = { ...notifState, smtp_host: body.smtp_host.toLowerCase() }
        return HttpResponse.json(notifState)
      }),
      http.all('*/api/*', () => HttpResponse.json({ error: 'unused in test' }, { status: 503 })),
    )

    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <Settings />
      </MemoryRouter>,
    )

    const alertsCard = screen.getByText('Alerts').closest('section')!
    expect(await within(alertsCard).findByDisplayValue('smtp.old.test')).toBeInTheDocument()
    const webhookInput = within(alertsCard).getByLabelText(/Discord webhook URL/)
    await user.type(webhookInput, 'https://discord.test/hook')
    const smtpHost = within(alertsCard).getByLabelText('SMTP host (fallback)')
    await user.clear(smtpHost)
    await user.type(smtpHost, 'SMTP.NEW.TEST')
    await user.click(within(alertsCard).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByText('Alert settings saved')).toBeInTheDocument())
    expect(await within(alertsCard).findByDisplayValue('smtp.new.test')).toBeInTheDocument()
    expect(webhookInput).toHaveValue('https://discord.test/hook')
  })
})
