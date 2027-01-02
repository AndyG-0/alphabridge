import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { server } from '../test/setup'
import Chat from './Chat'

const Where = () => <div data-testid="where">{useLocation().pathname}</div>
const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/chat/:sessionId?" element={<Chat />} />
      </Routes>
      <Where />
    </MemoryRouter>,
  )
const s1 = { id: 1, title: 'Retirement check', title_source: 'auto', updated_at: '2026-01-01', message_count: 2 }

describe('Chat sessions', () => {
  it('resumes a saved conversation from its URL', async () => {
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([s1])),
      http.get('*/api/chat/sessions/1', () =>
        HttpResponse.json({
          ...s1,
          messages: [
            { id: 1, role: 'user', content: 'Am I ok?', tools: [] },
            { id: 2, role: 'assistant', content: 'Yes.', tools: ['get_profile'] },
          ],
        }),
      ),
    )
    renderAt('/chat/1')
    expect(await screen.findByText('Am I ok?')).toBeInTheDocument()
    expect(screen.getByText('Yes.')).toBeInTheDocument()
    expect(screen.getByText(/get_profile/)).toBeInTheDocument()
  })

  it('creates a session on first send and moves the URL to it', async () => {
    let fetchedCreated = false
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([])),
      http.post('*/api/chat/sessions', () => HttpResponse.json({ ...s1, id: 5, messages: [] }, { status: 201 })),
      http.get('*/api/chat/sessions/5', () => {
        fetchedCreated = true
        return HttpResponse.json({ ...s1, id: 5, messages: [] })
      }),
      http.post('*/api/chat/sessions/5/messages', () =>
        HttpResponse.json({
          session: { ...s1, id: 5 },
          user: { id: 10, role: 'user', content: 'hello', tools: [] },
          assistant: { id: 11, role: 'assistant', content: 'hi there', tools: [] },
        }),
      ),
    )
    const user = userEvent.setup()
    renderAt('/chat')
    await user.type(screen.getByPlaceholderText('Ask about your plan…'), 'hello{Enter}')
    expect(await screen.findByText('hi there')).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/chat/5')
    expect(fetchedCreated).toBe(false)
  })

  it('clears messages and notes when starting a new chat and loads another session', async () => {
    const s2 = { id: 2, title: 'Tax plan', title_source: 'auto', updated_at: '2026-01-02', message_count: 1 }
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([s1, s2])),
      http.get('*/api/chat/sessions/1', () =>
        HttpResponse.json({
          ...s1,
          scenario: 'Retire at 52',
          memory: 'Keep cash buffer',
          messages: [{ id: 1, role: 'user', content: 'First session msg', tools: [] }],
        }),
      ),
      http.get('*/api/chat/sessions/2', () =>
        HttpResponse.json({
          ...s2,
          scenario: '',
          memory: '',
          messages: [{ id: 2, role: 'assistant', content: 'Second session msg', tools: [] }],
        }),
      ),
    )
    const user = userEvent.setup()
    renderAt('/chat/1')
    expect(await screen.findByText('First session msg')).toBeInTheDocument()
    expect(screen.getByDisplayValue('Retire at 52')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'New chat' }))
    expect(screen.getByTestId('where')).toHaveTextContent('/chat')
    expect(screen.queryByText('First session msg')).not.toBeInTheDocument()
    expect(screen.queryByDisplayValue('Retire at 52')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Tax plan' }))
    expect(await screen.findByText('Second session msg')).toBeInTheDocument()
    expect(screen.queryByText('First session msg')).not.toBeInTheDocument()
  })

  it('treats a malformed session id as a new chat without fetching it', async () => {
    const fetched: string[] = []
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([s1])),
      http.get('*/api/chat/sessions/:sid', ({ params }) => {
        fetched.push(String(params.sid))
        return HttpResponse.json({ error: 'not found' }, { status: 404 })
      }),
    )
    renderAt('/chat/abc')
    expect(await screen.findByRole('button', { name: 'Retirement check' })).toBeInTheDocument()
    expect(screen.getByPlaceholderText('Ask about your plan…')).toBeInTheDocument()
    expect(fetched).toEqual([])
  })

  it('ignores a slow response from a session the user already left', async () => {
    const s2 = { id: 2, title: 'Tax plan', title_source: 'auto', updated_at: '2026-01-02', message_count: 1 }
    let releaseFirst!: () => void
    const firstGate = new Promise<void>((resolve) => {
      releaseFirst = resolve
    })
    let firstDone = false
    const second = { ...s2, messages: [{ id: 2, role: 'assistant', content: 'Second session msg', tools: [] }] }
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([s1, s2])),
      http.get('*/api/chat/sessions/1', async () => {
        await firstGate
        firstDone = true
        return HttpResponse.json({ ...s1, messages: [{ id: 1, role: 'user', content: 'First session msg', tools: [] }] })
      }),
      http.get('*/api/chat/sessions/2', () => HttpResponse.json(second)),
    )
    const user = userEvent.setup()
    renderAt('/chat/1')
    await user.click(await screen.findByRole('button', { name: 'Tax plan' }))
    expect(await screen.findByText('Second session msg')).toBeInTheDocument()
    releaseFirst()
    await waitFor(() => expect(firstDone).toBe(true))
    // let the late response's .then run before asserting it changed nothing
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByText('Second session msg')).toBeInTheDocument()
    expect(screen.queryByText('First session msg')).not.toBeInTheDocument()
  })

  it('renders assistant markdown but keeps user text plain', async () => {
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([s1])),
      http.get('*/api/chat/sessions/1', () =>
        HttpResponse.json({
          ...s1,
          messages: [
            { id: 1, role: 'user', content: 'use **stars**', tools: [] },
            { id: 2, role: 'assistant', content: '**Yes** - see:\n\n- one\n- two', tools: [] },
          ],
        }),
      ),
    )
    renderAt('/chat/1')
    const bold = await screen.findByText('Yes', { selector: 'strong' })
    const reply = bold.closest('div')!
    expect(
      within(reply)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['one', 'two'])
    expect(screen.getByText('use **stars**')).toBeInTheDocument()
  })

  it('renames and deletes a session', async () => {
    let title = s1.title
    let deleted = false
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json(deleted ? [] : [{ ...s1, title }])),
      http.patch('*/api/chat/sessions/1', async ({ request }) => {
        title = ((await request.json()) as { title: string }).title
        return HttpResponse.json({ ...s1, title })
      }),
      http.delete('*/api/chat/sessions/1', () => {
        deleted = true
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const user = userEvent.setup()
    renderAt('/chat')
    await user.click(await screen.findByLabelText('Rename Retirement check'))
    const box = screen.getByLabelText('Conversation title')
    await user.clear(box)
    await user.type(box, 'Cash plan{Enter}')
    expect(await screen.findByText('Cash plan')).toBeInTheDocument()
    await user.click(screen.getByLabelText('Delete Cash plan'))
    await waitFor(() => expect(screen.queryByText('Cash plan')).not.toBeInTheDocument())
  })

  it('shows the server footer and saves scenario notes', async () => {
    const patches: unknown[] = []
    server.use(
      http.get('*/api/chat/sessions', () => HttpResponse.json([s1])),
      http.get('*/api/chat/sessions/1', () =>
        HttpResponse.json({
          ...s1,
          scenario: 'Retire at 52',
          memory: 'Spouse works to 55',
          messages: [{ id: 2, role: 'assistant', content: 'Yes.', tools: ['get_profile'], footer: 'General information only. Prompt v1.' }],
        }),
      ),
      http.patch('*/api/chat/sessions/1', async ({ request }) => {
        patches.push(await request.json())
        return HttpResponse.json(s1)
      }),
    )
    renderAt('/chat/1')
    expect(await screen.findByText(/General information only/)).toBeInTheDocument()
    expect(await screen.findByDisplayValue('Retire at 52')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText(/Notes the assistant should remember/), '!')
    await userEvent.click(screen.getByRole('button', { name: 'Save notes' }))
    await waitFor(() => expect(patches).toEqual([{ scenario: 'Retire at 52', memory: 'Spouse works to 55!' }]))
    expect(await screen.findByText('Saved')).toBeInTheDocument()
  })
})
