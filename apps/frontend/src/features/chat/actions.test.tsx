import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { chatAction, conversation, fakeApi, message, sse } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

import { ActionCards } from './ActionCards'
import { useChatStream, useMessages } from './useChat'

afterEach(() => setCsrfToken(null))

/** The chat feature as the assistant page composes it: messages, stream, cards. */
function Harness({ id }: { id: string }) {
  const messages = useMessages(id)
  const chat = useChatStream()
  return (
    <>
      <button onClick={() => void chat.send(id, 'Add milk')}>send</button>
      <ul aria-label="Messages">
        {messages.data?.map((m) => (
          <li key={m.id} data-testid={m.id}>
            {m.content}
            {m.role === 'assistant' && <ActionCards conversationId={id} messageId={m.id} />}
          </li>
        ))}
        <ActionCards conversationId={id} messageId={null} />
      </ul>
    </>
  )
}

function setup(seed: Parameters<typeof fakeApi>[0], overrides?: Parameters<typeof fakeApi>[1]) {
  const c = conversation()
  const api = fakeApi({ conversations: [c], ...seed }, overrides)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <Harness id={c.id} />
    </QueryClientProvider>,
  )
  return { c, api, client, view }
}

describe('assistant action cards', () => {
  it('rebuilds cards from the API under their message and undoes one', async () => {
    setCsrfToken('csrf-1')
    const c = conversation()
    const reply = message({ conversation_id: c.id, role: 'assistant', content: 'Done' })
    const updated = chatAction({
      conversation_id: c.id,
      message_id: reply.id,
      operation: 'update',
      label: 'Pay rent',
      fields: ['due_date', 'status'],
    })
    const orphan = chatAction({
      conversation_id: c.id,
      entity: 'reminder',
      operation: 'delete',
      label: 'Old, 2026-12-21 18:00',
    })
    const api = fakeApi({ conversations: [c], messages: [reply], actions: [updated, orphan] })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const refetchTasks = vi.fn()
    client.setQueryData(['tasks'], [])
    client.getQueryCache().subscribe((e) => {
      if (e.type === 'updated' && e.action.type === 'invalidate') refetchTasks()
    })
    render(
      <QueryClientProvider client={client}>
        <Harness id={c.id} />
      </QueryClientProvider>,
    )

    const card = await screen.findByText('Updated task “Pay rent” (due date, status)')
    expect(screen.getByTestId(reply.id)).toContainElement(card)
    expect(screen.getByText('Deleted reminder “Old, 2026-12-21 18:00”')).toBeInTheDocument()
    expect(screen.getByTestId(reply.id)).not.toContainElement(
      screen.getByText('Deleted reminder “Old, 2026-12-21 18:00”'),
    )

    await userEvent.click(
      screen.getByRole('button', { name: 'Undo: Updated task “Pay rent” (due date, status)' }),
    )
    await waitFor(() => expect(screen.getAllByText('Undone')).toHaveLength(1))
    expect(api.sent('POST', '/ai/actions')[0]!.csrf).toBe('csrf-1')
    expect(api.sent('POST', '/ai/actions')[0]!.path).toBe(`/ai/actions/${updated.id}/undo`)
    expect(refetchTasks).toHaveBeenCalled()
    expect(screen.getAllByRole('button', { name: /^Undo/ })).toHaveLength(1)
  })

  it('renders a memory card and refreshes memories when it is undone', async () => {
    setCsrfToken('csrf-1')
    const c = conversation()
    const a = chatAction({
      conversation_id: c.id,
      entity: 'memory',
      operation: 'create',
      label: 'Prefers short answers',
    })
    fakeApi({ conversations: [c], actions: [a] })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const refetchMemories = vi.fn()
    client.setQueryData(['memories', 'list'], [])
    client.getQueryCache().subscribe((e) => {
      if (e.type === 'updated' && e.action.type === 'invalidate') {
        if (e.query.queryKey[0] === 'memories') refetchMemories()
      }
    })
    render(
      <QueryClientProvider client={client}>
        <Harness id={c.id} />
      </QueryClientProvider>,
    )

    await userEvent.click(
      await screen.findByRole('button', { name: 'Undo: Created memory “Prefers short answers”' }),
    )
    await waitFor(() => expect(screen.getByText('Undone')).toBeInTheDocument())
    expect(refetchMemories).toHaveBeenCalled()
  })

  it('shows an action streamed during a reply, then attaches it to the stored reply', async () => {
    setup({
      replyActions: [{ entity: 'task', operation: 'create', label: 'Buy milk', fields: [] }],
    })
    await userEvent.click(screen.getByText('send'))
    expect(await screen.findByText('Created task “Buy milk”')).toBeInTheDocument()
    // After the stream the refetch assigns the stored message id: it sits with the reply.
    await waitFor(() => {
      const li = screen.getByText('Created task “Buy milk”').closest('[data-testid]')
      expect(li).toHaveTextContent('Hello')
    })
  })

  it('shows the server message inline on a 409 and ignores unknown events', async () => {
    const c = conversation()
    const a = chatAction({ conversation_id: c.id, label: 'Buy milk' })
    fakeApi(
      { conversations: [c], actions: [a] },
      {
        [`POST /ai/actions/${a.id}/undo`]: () =>
          Response.json(
            { error: { code: 'action_conflict', message: 'The task changed since.' } },
            { status: 409 },
          ),
        [`POST /conversations/${c.id}/messages/stream`]: () =>
          sse([
            ['mystery', { x: 1 }],
            ['message_completed', { message: null, truncated: false, budget: null }],
          ]),
      },
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Harness id={c.id} />
      </QueryClientProvider>,
    )
    await userEvent.click(await screen.findByRole('button', { name: /^Undo/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The task changed since.')
    expect(screen.getByRole('button', { name: /^Undo/ })).toBeEnabled()

    await userEvent.click(screen.getByText('send'))
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument())
  })
})

describe('assistant page', () => {
  it('shows the changes of a reply with Undo on the real page', async () => {
    const api = fakeApi({
      reply: ['Added it.'],
      replyActions: [{ entity: 'task', operation: 'create', label: 'Buy milk', fields: [] }],
    })
    renderApp('/assistant/new')

    expect(await screen.findByText('How can I help?', {}, { timeout: 10_000 })).toBeInTheDocument()
    await userEvent.type(
      await screen.findByRole('textbox', { name: 'Message' }),
      'Add a task to buy milk{Enter}',
    )

    // Once the reply is stored the card is part of it; click that one, not the streaming copy.
    const reply = (await screen.findByText('Added it.')).closest('li')!
    const undo = await within(reply).findByRole('button', { name: 'Undo: Created task “Buy milk”' })
    // The text was written after the change, so it goes after it.
    expect(reply.textContent).toMatch(/Created task “Buy milk”.*Added it\./)
    await userEvent.click(undo)
    expect(await within(reply).findByText('Undone')).toBeInTheDocument()
    expect(api.sent('POST', '/ai/actions')).toHaveLength(1)
  })

  it('keeps the change of a reply that was lost next to its question', async () => {
    const c = conversation()
    const at = (minute: number) => ({
      conversation_id: c.id,
      created_at: `2026-11-01T09:0${minute}:00Z`,
    })
    fakeApi({
      conversations: [c],
      messages: [
        message({ ...at(0), content: 'Add milk' }),
        message({ ...at(2), content: 'And now?' }),
        message({ ...at(3), role: 'assistant', content: 'All done.' }),
      ],
      actions: [chatAction({ ...at(1), label: 'Buy milk' })],
    })
    renderApp(`/assistant/${c.id}`)

    const thread = await screen.findByRole('list', { name: 'Messages' }, { timeout: 10_000 })
    await within(thread).findByText('Created task “Buy milk”')
    expect(thread.textContent).toMatch(/Add milk.*Created task.*And now\?.*All done\./)
    expect(within(thread).getAllByText('Created task “Buy milk”')).toHaveLength(1)
  })
})
