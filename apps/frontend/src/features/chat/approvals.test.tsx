import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import type { Approval } from '@/features/chat/api'
import { chatAction, chatApproval, conversation, fakeApi, message } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

/** The real page, on a stored reply that asked for one change. */
function open(
  approval: Partial<Approval> = {},
  overrides?: (id: string) => Parameters<typeof fakeApi>[1],
) {
  const c = conversation()
  const reply = message({ conversation_id: c.id, role: 'assistant', content: 'It waits for you.' })
  const asked = chatApproval({ conversation_id: c.id, message_id: reply.id, ...approval })
  const api = fakeApi(
    { conversations: [c], messages: [reply], approvals: [asked] },
    overrides?.(asked.id),
  )
  renderApp(`/assistant/${c.id}`)
  return { api, asked }
}

const inReply = async () =>
  within((await screen.findByText('It waits for you.', {}, { timeout: 10_000 })).closest('li')!)

describe('approval cards', () => {
  it('scrolls to the very bottom, also when the cards load after the messages', async () => {
    // jsdom has no layout: every row counts as 100 px.
    const height = vi
      .spyOn(HTMLElement.prototype, 'scrollHeight', 'get')
      .mockImplementation(function (this: HTMLElement) {
        return this.querySelectorAll('[aria-label="Messages"] li').length * 100
      })
    const c = conversation()
    const reply = message({ conversation_id: c.id, role: 'assistant', content: 'It is done.' })
    const done = chatAction({ conversation_id: c.id, message_id: reply.id })
    let answer: (cards: Response) => void = () => {}
    fakeApi(
      { conversations: [c], messages: [reply] },
      { 'GET /ai/actions': () => new Promise<Response>((resolve) => (answer = resolve)) },
    )
    renderApp(`/assistant/${c.id}`)
    await screen.findByText('It is done.', {}, { timeout: 10_000 })
    await waitFor(() => expect(document.querySelector('.chat-scroller')?.scrollTop).toBe(100))
    answer(Response.json({ items: [done], total: 1, limit: 100, offset: 0 }))
    await screen.findByRole('button', { name: /^Undo/ })
    await waitFor(() => expect(document.querySelector('.chat-scroller')?.scrollTop).toBe(200))
    height.mockRestore()
  })

  it('approves a deletion with the hash that was shown, and then offers Undo', async () => {
    const { api, asked } = open()
    const reply = await inReply()
    expect(await reply.findByText('Delete task “Buy milk”')).toBeInTheDocument()
    expect(reply.queryByText(/calendar/)).not.toBeInTheDocument()
    expect(reply.getByText(/^Expires /)).toBeInTheDocument()

    await userEvent.click(reply.getByRole('button', { name: 'Approve: Delete task “Buy milk”' }))
    expect(
      await reply.findByRole('button', { name: 'Undo: Deleted task “Buy milk”' }),
    ).toBeInTheDocument()
    expect(reply.queryByRole('button', { name: /^Approve/ })).not.toBeInTheDocument()
    const [sent] = api.sent('POST', '/ai/approvals')
    expect(sent!.path).toBe(`/ai/approvals/${asked.id}/approve`)
    expect(sent!.body).toEqual({ args_hash: asked.args_hash })
    expect(sent!.csrf).toBe('csrf-1')
  })

  it('rejects a request, which changes nothing', async () => {
    const { api, asked } = open()
    const reply = await inReply()
    await userEvent.click(await reply.findByRole('button', { name: /^Reject/ }))
    expect(await reply.findByText('Rejected. Nothing changed.')).toBeInTheDocument()
    expect(reply.queryByRole('button', { name: /^(Approve|Undo)/ })).not.toBeInTheDocument()
    expect(api.sent('POST', '/ai/approvals').map((c) => c.path)).toEqual([
      `/ai/approvals/${asked.id}/deny`,
    ])
  })

  it('shows every value in full and warns when the calendar was read', async () => {
    const long = `Line one\n${'x'.repeat(900)} the end`
    open({
      tool: 'update_task',
      tier: 'L1',
      provenance: 'calendar',
      label: 'Pay rent',
      args: { id: 'hidden-id', title: 'Pay <b>Eve</b>', description: long, due_date: null },
    })
    const reply = await inReply()
    expect(await reply.findByText('Update task “Pay rent”')).toBeInTheDocument()
    expect(reply.getByText(/Asked after reading your calendar/)).toBeInTheDocument()
    expect(reply.getByText('Pay <b>Eve</b>')).toBeInTheDocument()
    expect(
      reply.getByText((_, el) => el?.tagName === 'DD' && el.textContent === long),
    ).toBeVisible()
    expect(reply.getByText('due date').nextSibling).toHaveTextContent('(cleared)')
    expect(reply.queryByText('hidden-id')).not.toBeInTheDocument()
  })

  it('shows what a change takes the place of, with dates that can be read', async () => {
    open({
      tool: 'update_task',
      tier: 'L1',
      label: 'Pay rent',
      args: { id: 'x', title: 'Pay all', due_date: '2026-12-31', priority: 'high' },
      before: { title: 'Pay rent', due_date: null, priority: 'high' },
    })
    const reply = await inReply()
    await reply.findByText('Update task “Pay rent”')
    const value = (name: string) => reply.getByText(name).nextSibling
    expect(value('title')).toHaveTextContent('Now: Pay rentPay all')
    expect(value('due date')).toHaveTextContent('Now: (empty)31 Dec 2026')
    expect(value('priority')).toHaveTextContent(/^high$/)
  })

  it('shows the time of a new reminder as it was asked', async () => {
    open({
      tool: 'create_reminder',
      tier: 'L1',
      label: null,
      args: { text: 'Call Ada', at: '2026-12-31T09:30' },
    })
    expect(await (await inReply()).findByText(/31 Dec 2026, 09:30/)).toBeInTheDocument()
  })

  it('names a new item by its own title', async () => {
    open({ tool: 'create_task', tier: 'L1', label: null, args: { title: 'Call Ada' } })
    expect(await (await inReply()).findByText('Create task “Call Ada”')).toBeInTheDocument()
  })

  it('stops offering the buttons once the time is over', async () => {
    open({ expires_at: new Date(Date.now() + 1_500).toISOString() })
    const reply = await inReply()
    expect(
      await reply.findByText(/^Expired\. Nothing changed\./, {}, { timeout: 3_000 }),
    ).toBeInTheDocument()
    expect(reply.queryByRole('button', { name: /^(Approve|Reject)/ })).not.toBeInTheDocument()
  })

  it('says why an approved change could not be done', async () => {
    const { api } = open({}, (id) => ({
      [`POST /ai/approvals/${id}/approve`]: () => {
        const approval = api.db.approvals[0]!
        approval.status = 'failed'
        return Response.json({ approval, action: null, error: 'No task with that id.' })
      },
    }))
    const reply = await inReply()
    await userEvent.click(await reply.findByRole('button', { name: /^Approve/ }))
    expect(
      await reply.findByText(
        'Approved, but it could not be done. Nothing changed. No task with that id.',
      ),
    ).toBeInTheDocument()
  })

  it('shows the real state when it was already decided somewhere else', async () => {
    const { api } = open()
    const reply = await inReply()
    const approve = await reply.findByRole('button', { name: /^Approve/ })
    act(() => {
      api.db.approvals[0]!.status = 'denied'
    })
    await userEvent.click(approve)
    expect(await reply.findByRole('alert')).toHaveTextContent('This request was already decided.')
    expect(await reply.findByText('Rejected. Nothing changed.')).toBeInTheDocument()
  })

  it('appears while the reply is streamed and stays under it once stored', async () => {
    fakeApi({ reply: ['It waits for you.'], replyApprovals: [{ label: 'Old list' }] })
    renderApp('/assistant/new')
    await userEvent.type(
      await screen.findByRole('textbox', { name: 'Message' }, { timeout: 10_000 }),
      'Delete the old list{Enter}',
    )
    const reply = await inReply()
    await waitFor(() => expect(reply.getByText('Delete task “Old list”')).toBeInTheDocument())
    expect(screen.getAllByText('Delete task “Old list”')).toHaveLength(1)
  })
})
