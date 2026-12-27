import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import {
  aiSettings,
  budget,
  conversation,
  fakeApi,
  message,
  modelNotVerified,
  serverError,
  sse,
  withoutKey,
} from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

const composer = () => screen.findByRole('textbox', { name: 'Message' })
const thread = () => screen.findByRole('list', { name: 'Messages' })
const picker = () => screen.findByRole('button', { name: /^Model: / })
const choices = (group: 'Model' | 'Effort') =>
  within(screen.getByRole('group', { name: group })).getAllByRole('button')
const choice = (group: 'Model' | 'Effort', name: RegExp) =>
  within(screen.getByRole('group', { name: group })).getByRole('button', { name })

describe('assistant', () => {
  it('starts a conversation, streams the reply and renders it as safe Markdown', async () => {
    const api = fakeApi({
      reply: ['Use **bold**, ', '<script>alert(1)</script> and [docs](https://example.com)'],
    })
    const router = renderApp('/assistant/new')

    // First render of the lazy assistant page in this run: its cold import can exceed the
    // global 5 s wait when every test file runs in parallel.
    expect(await screen.findByText('How can I help?', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(await picker()).toHaveAccessibleName('Model: GPT-6 Luna. Effort: Medium')
    await userEvent.type(await composer(), 'What is a monad?{Enter}')

    const messages = await thread()
    await waitFor(() => expect(within(messages).getAllByRole('listitem')).toHaveLength(2))
    const [question, answer] = within(messages).getAllByRole('listitem')
    expect(question).toHaveTextContent('What is a monad?')
    expect(within(answer!).getByText('bold').tagName).toBe('STRONG')
    // Raw HTML in a reply is shown as text, never executed or inserted as markup.
    expect(answer).toHaveTextContent('<script>alert(1)</script>')
    expect(answer!.querySelector('script')).toBeNull()
    const link = within(answer!).getByRole('link', { name: 'docs' })
    expect(link).toHaveAttribute('href', 'https://example.com')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')

    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/assistant\/(?!new).+/))
    expect(api.sent('POST', '/conversations')).toHaveLength(2) // create, then stream
    const stream = api.sent('POST', '/conversations').at(-1)!
    expect(stream.path).toMatch(/\/messages\/stream$/)
    expect(stream.body).toEqual({ content: 'What is a monad?' })
    expect(stream.csrf).toBe('csrf-1')

    // The conversation is named after the first question and listed.
    const list = screen.getByRole('navigation', { name: 'Conversations' })
    expect(await within(list).findByRole('link', { name: 'What is a monad?' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(await composer()).toHaveValue('')
  })

  it('opens an existing conversation with its history and message states', async () => {
    const c = conversation({ title: 'Trip plan' })
    fakeApi({
      conversations: [c, conversation({ title: 'Other' })],
      messages: [
        message({ conversation_id: c.id, content: 'Where to?' }),
        message({
          conversation_id: c.id,
          role: 'assistant',
          content: 'Lisbon',
          status: 'truncated',
        }),
        message({
          conversation_id: c.id,
          role: 'assistant',
          content: 'Or Por',
          status: 'interrupted',
        }),
      ],
    })
    renderApp(`/assistant/${c.id}`)

    const items = within(await thread()).getAllByRole('listitem')
    expect(items).toHaveLength(3)
    expect(items[0]).toHaveTextContent('Where to?')
    expect(items[1]).toHaveTextContent('Cut off at the output limit')
    expect(items[2]).toHaveTextContent('Stopped before it finished')
    expect(screen.getByRole('heading', { level: 1, name: 'Trip plan' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('link', { name: 'Other' }))
    expect(await screen.findByText('How can I help?')).toBeInTheDocument()
  })

  it('shows the list first on its own route and an empty state', async () => {
    fakeApi()
    renderApp('/assistant')
    expect(await screen.findByText(/No conversations yet/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'New conversation' })).toHaveAttribute(
      'href',
      '/assistant/new',
    )
  })

  it('renames and deletes a conversation', async () => {
    const c = conversation({ title: 'Old name' })
    const api = fakeApi({ conversations: [c] })
    const router = renderApp(`/assistant/${c.id}`)

    await userEvent.click(await screen.findByRole('button', { name: 'Rename conversation' }))
    const dialog = screen.getByRole('dialog', { name: 'Rename conversation' })
    const input = within(dialog).getByLabelText('Title')
    expect(input).toHaveValue('Old name')
    await userEvent.clear(input)
    await userEvent.type(input, 'New name{Enter}')
    expect(await screen.findByRole('heading', { level: 1, name: 'New name' })).toBeInTheDocument()
    expect(api.sent('PATCH', '/conversations')[0]?.body).toEqual({ title: 'New name' })

    await userEvent.click(screen.getByRole('button', { name: 'Delete conversation' }))
    const confirm = screen.getByRole('alertdialog', { name: 'Delete this conversation?' })
    expect(confirm).toHaveAccessibleDescription(/usage it consumed stays/)
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    expect(api.sent('DELETE', '/conversations')).toHaveLength(0)

    await userEvent.click(screen.getByRole('button', { name: 'Delete conversation' }))
    await userEvent.click(
      within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete conversation' }),
    )
    await waitFor(() => expect(router.state.location.pathname).toBe('/assistant'))
    expect(await screen.findByText(/No conversations yet/)).toBeInTheDocument()
  })

  it('explains a refused request and keeps the message for another try', async () => {
    const c = conversation()
    fakeApi(
      { conversations: [c] },
      {
        [`POST /conversations/${c.id}/messages/stream`]: () =>
          Response.json(
            {
              error: {
                code: 'budget_exceeded',
                message: 'This request could exceed your monthly AI budget of €10.00.',
              },
            },
            { status: 402 },
          ),
      },
    )
    renderApp(`/assistant/${c.id}`)

    const box = await composer()
    await userEvent.type(box, 'Expensive question{Enter}')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('could exceed your monthly AI budget')
    expect(within(alert).getByRole('link', { name: 'Open settings' })).toHaveAttribute(
      'href',
      '/settings',
    )
    expect(within(alert).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    await waitFor(() => expect(box).toHaveValue('Expensive question'))
    expect(screen.queryByRole('list', { name: 'Messages' })).not.toBeInTheDocument()
  })

  it('shows a provider failure mid-reply and retries without resending the question', async () => {
    const c = conversation({ title: 'Chat' })
    const asked = message({ conversation_id: c.id, content: 'Tell me more' })
    const partial = message({
      conversation_id: c.id,
      role: 'assistant',
      content: 'Half an ans',
      status: 'error',
    })
    let attempt = 0
    const api = fakeApi(
      { conversations: [c] },
      {
        [`POST /conversations/${c.id}/messages/stream`]: () => {
          attempt += 1
          if (attempt === 1) {
            api.db.messages.push(asked, partial)
            return sse([
              [
                'message_started',
                { conversation: c, user_message: asked, provider: 'anthropic', model: 'm' },
              ],
              ['content_delta', { text: 'Half an ans' }],
              [
                'error',
                {
                  code: 'provider_timeout',
                  message: 'The provider took too long to respond.',
                  retryable: true,
                  message_saved: partial,
                  budget: null,
                },
              ],
            ])
          }
          const answer = message({
            conversation_id: c.id,
            role: 'assistant',
            content: 'Full answer',
          })
          api.db.messages.push(answer)
          return sse([
            [
              'message_started',
              { conversation: c, user_message: null, provider: 'anthropic', model: 'm' },
            ],
            ['content_delta', { text: 'Full answer' }],
            ['message_completed', { message: answer, truncated: false, budget: null }],
          ])
        },
      },
    )
    renderApp(`/assistant/${c.id}`)

    await userEvent.type(await composer(), 'Tell me more{Enter}')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The provider took too long to respond.')
    expect(await screen.findByText('Incomplete: the provider failed')).toBeInTheDocument()

    await userEvent.click(within(alert).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Full answer')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
    const streams = api.sent('POST', `/conversations/${c.id}/messages/stream`)
    expect(streams.map((s) => s.body)).toEqual([{ content: 'Tell me more' }, {}])
    expect(screen.getAllByText('Tell me more')).toHaveLength(1)
  })

  it('explains a reply cut off before any text instead of letting it vanish', async () => {
    const c = conversation({ title: 'Chat' })
    const asked = message({ conversation_id: c.id, content: 'Hard question' })
    const api = fakeApi(
      { conversations: [c] },
      {
        [`POST /conversations/${c.id}/messages/stream`]: () => {
          api.db.messages.push(asked)
          return sse([
            [
              'message_started',
              { conversation: c, user_message: asked, provider: 'openai', model: 'm' },
            ],
            ['message_completed', { message: null, truncated: true, budget: null }],
          ])
        },
      },
    )
    renderApp(`/assistant/${c.id}`)

    await userEvent.type(await composer(), 'Hard question{Enter}')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('reached the output limit before writing an answer')
    expect(within(alert).getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(within(alert).getByRole('link', { name: 'Open settings' })).toHaveAttribute(
      'href',
      '/settings',
    )
  })

  it('reports a connection that drops before the reply finishes', async () => {
    const c = conversation()
    const asked = message({ conversation_id: c.id, content: 'Hi' })
    fakeApi(
      { conversations: [c] },
      {
        [`POST /conversations/${c.id}/messages/stream`]: () =>
          sse([
            [
              'message_started',
              { conversation: c, user_message: asked, provider: 'anthropic', model: 'm' },
            ],
            ['content_delta', { text: 'Star' }],
          ]),
      },
    )
    renderApp(`/assistant/${c.id}`)
    await userEvent.type(await composer(), 'Hi{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('The connection was lost')
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  it('goes on with a reply while the owner looks at another page', async () => {
    const c = conversation({ title: 'Trip' })
    const other = conversation({ title: 'Other' })
    const asked = message({ conversation_id: c.id, content: 'Long one' })
    const answer = message({ conversation_id: c.id, role: 'assistant', content: 'All done' })
    const api = fakeApi({ conversations: [c, other] })
    let aborted = false
    let finish = () => {}
    const original = globalThis.fetch
    vi.stubGlobal('fetch', (input: string, init?: RequestInit) => {
      if (!input.endsWith('/messages/stream')) return original(input, init)
      init?.signal?.addEventListener('abort', () => (aborted = true))
      const encoder = new TextEncoder()
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          const event = (name: string, data: unknown) =>
            controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`))
          event('message_started', {
            conversation: c,
            user_message: asked,
            provider: 'a',
            model: 'm',
          })
          event('content_delta', { text: 'Working on it' })
          finish = () => {
            api.db.messages.push(asked, answer)
            event('message_completed', { message: answer, truncated: false, budget: null })
            controller.close()
          }
        },
      })
      return Promise.resolve(new Response(body))
    })
    const router = renderApp(`/assistant/${c.id}`)
    await userEvent.type(await composer(), 'Long one{Enter}')
    await screen.findByText('Working on it')

    // Another conversation: it can be written, but not sent until the first one ends.
    await userEvent.click(screen.getByRole('link', { name: 'Other' }))
    expect(await screen.findByText(/still answering in/)).toBeInTheDocument()
    await userEvent.type(await composer(), 'Next{Enter}')
    expect(await composer()).toHaveValue('Next')
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()

    await act(() => router.navigate('/tasks'))
    await act(() => router.navigate(`/assistant/${c.id}`))
    expect(await screen.findByText('Working on it')).toBeInTheDocument()
    expect(aborted).toBe(false)
    act(() => finish())
    expect(await screen.findByText('All done')).toBeInTheDocument()

    await act(() => router.navigate(`/assistant/${other.id}`))
    expect(await composer()).toHaveValue('Next')
    expect(screen.queryByText(/still answering in/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled()
  })

  it.each([
    ['the conversation cannot be created', 'POST /conversations'],
    ['the message is refused', 'stream'],
  ])('gives the first message back when %s', async (_, failing) => {
    const c = conversation()
    fakeApi(
      {},
      failing === 'stream'
        ? {
            'POST /conversations': () => Response.json(c, { status: 201 }),
            [`POST /conversations/${c.id}/messages/stream`]: serverError,
          }
        : { [failing]: serverError },
    )
    renderApp('/assistant/new')
    await userEvent.type(await composer(), 'My first question{Enter}')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await waitFor(async () => expect(await composer()).toHaveValue('My first question'))
  })

  it('lets a reply in progress be stopped', async () => {
    const c = conversation()
    const asked = message({ conversation_id: c.id, content: 'Long one' })
    let aborted = false
    fakeApi({ conversations: [c] })
    // A stream that stays open until the request is aborted.
    const original = globalThis.fetch
    vi.stubGlobal('fetch', (input: string, init?: RequestInit) => {
      if (!input.endsWith('/messages/stream')) return original(input, init)
      const encoder = new TextEncoder()
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          const event = (name: string, data: unknown) =>
            controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`))
          event('message_started', {
            conversation: c,
            user_message: asked,
            provider: 'a',
            model: 'm',
          })
          event('content_delta', { text: 'Working on it' })
          init?.signal?.addEventListener('abort', () => {
            aborted = true
            controller.error(new DOMException('Aborted', 'AbortError'))
          })
        },
      })
      return Promise.resolve(new Response(body))
    })
    renderApp(`/assistant/${c.id}`)

    await userEvent.type(await composer(), 'Long one{Enter}')
    expect(await screen.findByText('Working on it')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Send message' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop generating' }))

    await waitFor(() => expect(aborted).toBe(true))
    expect(await screen.findByRole('button', { name: 'Send message' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument() // stopping is not an error
  })

  it('blocks sending when the provider has no API key', async () => {
    fakeApi({ aiSettings: withoutKey(aiSettings(), 'openai') })
    renderApp('/assistant/new')

    expect(await screen.findByText(/OpenAI has no API key on the server/)).toBeInTheDocument()
    expect(await composer()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
  })

  it('explains an unverified stored model and never sends with another one', async () => {
    // A selection stored before Anthropic became unverified: kept, explained, blocked.
    const api = fakeApi({
      aiSettings: aiSettings({ provider: 'anthropic', model: 'claude-opus-5-5' }),
    })
    renderApp('/assistant/new')

    // The page renders the stored model (whose prices are null) by its label.
    expect(await picker()).toHaveAccessibleName('Model: Claude Opus 5.5')
    const status = await screen.findByText(
      /Your selected model, claude-opus-5-5, is not available: its details have not been verified/,
    )
    expect(within(status).getByRole('link', { name: 'Open settings' })).toHaveAttribute(
      'href',
      '/settings',
    )
    expect(await composer()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    expect(document.body.textContent).not.toMatch(/null|NaN/)
    expect(api.sent('POST', '/conversations')).toHaveLength(0)
    expect(api.sent('PATCH', '/ai/settings')).toHaveLength(0) // nothing selected in its place

    // The unusable model stays visible, and choosing a usable one here unblocks the chat.
    await userEvent.click(await picker())
    const stored = choice('Model', /^Claude Opus 5.5/)
    expect(stored).toHaveTextContent('unverified')
    expect(stored).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(choice('Model', /^GPT-6 Luna/))
    await waitFor(async () => expect(await composer()).toBeEnabled())
  })

  it('switches model from the chat, offering only usable models with their price', async () => {
    const api = fakeApi()
    renderApp('/assistant/new')

    // Closed, only the name and the effort show; the prices are in the list.
    expect(await picker()).toHaveTextContent(/^GPT-6 LunaMedium$/)
    await userEvent.click(await picker())
    expect(choices('Model').every((o) => /^GPT.+\$.+ \/ \$/.test(o.textContent))).toBe(true)

    await userEvent.click(choice('Model', /^GPT-6.1 Terra/))
    await waitFor(() =>
      expect(choice('Model', /^GPT-6.1 Terra/)).toHaveAttribute('aria-pressed', 'true'),
    )
    // Still open, to choose the effort next.
    expect(choice('Effort', /^High/)).toBeInTheDocument()
    expect(api.sent('PATCH', '/ai/settings').map((call) => call.body)).toEqual([
      { provider: 'openai', model: 'gpt-6.1-terra' },
    ])
    await waitFor(async () => expect(await composer()).toBeEnabled())
  })

  it('changes how much the model thinks, offering only its own levels', async () => {
    const api = fakeApi()
    renderApp('/assistant/new')

    await userEvent.click(await picker())
    expect(choices('Effort').map((o) => o.textContent)).toEqual([
      'None',
      'Low',
      'MediumDefault',
      'High',
      'Extra high',
      'Max',
    ])
    expect(choice('Effort', /^Medium/)).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(choice('Effort', /^Extra high/))
    await waitFor(async () => expect(await picker()).toHaveAccessibleName(/Effort: Extra high$/))
    await waitFor(() =>
      expect(choice('Effort', /^Medium/)).toHaveAttribute('aria-disabled', 'false'),
    )
    await userEvent.click(choice('Effort', /^Medium/))
    await waitFor(async () => expect(await picker()).toHaveAccessibleName(/Effort: Medium$/))
    expect(api.sent('PATCH', '/ai/settings').map((call) => call.body)).toEqual([
      { reasoning_effort: 'xhigh' },
      { reasoning_effort: null },
    ])
  })

  it('does not offer effort for a model without levels', async () => {
    const settings = aiSettings()
    const plain = {
      ...settings,
      providers: settings.providers.map((p) => ({
        ...p,
        models: p.models.map((m) => ({ ...m, reasoning_efforts: null })),
      })),
    }
    fakeApi({ aiSettings: plain })
    renderApp('/assistant/new')
    await userEvent.click(await picker())
    expect(choices('Model').length).toBeGreaterThan(0)
    expect(screen.queryByRole('group', { name: 'Effort' })).not.toBeInTheDocument()
  })

  it('explains that the effort could not be changed', async () => {
    fakeApi({}, { 'PATCH /ai/settings': serverError })
    renderApp('/assistant/new')
    await userEvent.click(await picker())
    await userEvent.click(choice('Effort', /^High/))
    expect(await screen.findByText(/The effort could not be changed/)).toBeInTheDocument()
    expect(await picker()).toHaveAccessibleName(/Effort: Medium$/)
  })

  it('offers "Default" for a model that does not say its usual effort', async () => {
    const settings = aiSettings()
    const api = fakeApi({
      aiSettings: {
        ...settings,
        reasoning_effort: 'high',
        providers: settings.providers.map((p) => ({
          ...p,
          models: p.models.map((m) => ({ ...m, default_reasoning_effort: null })),
        })),
      },
    })
    renderApp('/assistant/new')
    await userEvent.click(await picker())
    await userEvent.click(choice('Effort', /^Default/))
    await waitFor(async () => expect(await picker()).toHaveAccessibleName(/Effort: Default$/))
    expect(api.sent('PATCH', '/ai/settings')[0]?.body).toEqual({ reasoning_effort: null })
  })

  it('works with the keyboard and closes on Escape or a click outside', async () => {
    fakeApi()
    renderApp('/assistant/new')
    const button = await picker()

    button.focus()
    await userEvent.keyboard('{Enter}')
    expect(choice('Model', /^GPT-6 Luna/)).toHaveFocus()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('group', { name: 'Model' })).not.toBeInTheDocument()
    expect(button).toHaveFocus()

    await userEvent.click(button)
    await userEvent.click(await composer())
    expect(screen.queryByRole('group', { name: 'Model' })).not.toBeInTheDocument()
  })

  it('holds messages while the model is being changed', async () => {
    let finish: (response: Response) => void = () => {}
    const api = fakeApi(
      {},
      { 'PATCH /ai/settings': () => new Promise<Response>((resolve) => (finish = resolve)) },
    )
    renderApp('/assistant/new')

    await userEvent.click(await picker())
    await userEvent.click(choice('Model', /^GPT-6.1 Terra/))
    expect(await composer()).toBeDisabled()
    // A second choice waits for the first one.
    expect(choice('Model', /^GPT-6.1 Terra/)).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(choice('Effort', /^High/))
    expect(api.sent('PATCH', '/ai/settings')).toHaveLength(1)

    // A refused change leaves the stored model selected and the chat usable.
    finish(serverError())
    expect(await screen.findByText(/The model could not be changed/)).toBeInTheDocument()
    expect(await picker()).toHaveAccessibleName(/^Model: GPT-6 Luna/)
    expect(await composer()).toBeEnabled()
  })

  it('shows a model_not_verified refusal from the server and keeps the message', async () => {
    const c = conversation()
    const api = fakeApi(
      { conversations: [c] },
      {
        [`POST /conversations/${c.id}/messages/stream`]: () =>
          modelNotVerified('anthropic', 'claude-opus-5-5', 'Claude Opus 5.5'),
      },
    )
    renderApp(`/assistant/${c.id}`)

    const box = await composer()
    await userEvent.type(box, 'Still there?{Enter}')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Claude Opus 5.5 (anthropic) is not available')
    expect(within(alert).getByRole('link', { name: 'Open settings' })).toBeInTheDocument()
    expect(within(alert).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    await waitFor(() => expect(box).toHaveValue('Still there?'))
    // One refused attempt; no retry with another model, no settings change.
    expect(api.sent('POST', `/conversations/${c.id}/messages/stream`)).toHaveLength(1)
    expect(api.sent('PATCH', '/ai/settings')).toHaveLength(0)
  })

  it('warns as the budget fills and blocks when it is reached', async () => {
    fakeApi({
      budget: budget({ spent_eur: 8.2, remaining_eur: 1.8, percent: 82, reached: [50, 80] }),
    })
    renderApp('/assistant/new')
    expect(await screen.findByText(/82% of this month's AI budget is used/)).toBeInTheDocument()
    expect(await composer()).toBeEnabled()
  })

  it('blocks the composer when the budget is exhausted', async () => {
    fakeApi({
      budget: budget({
        spent_eur: 10,
        remaining_eur: 0,
        percent: 100,
        reached: [50, 80, 100],
        blocked: true,
      }),
    })
    renderApp('/assistant/new')
    expect(await screen.findByText(/Monthly AI budget reached/)).toBeInTheDocument()
    expect(await composer()).toBeDisabled()
  })

  it('copies assistant replies and code blocks to the clipboard without disabling the button', async () => {
    const c = conversation({ title: 'Snippets' })
    fakeApi({
      conversations: [c],
      messages: [
        message({
          conversation_id: c.id,
          role: 'assistant',
          content: 'Try this:\n\n```ts\nconst x = 42\n```',
        }),
      ],
    })
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })

    renderApp(`/assistant/${c.id}`)
    const copyCode = await screen.findByRole('button', { name: 'Copy code' })
    await userEvent.click(copyCode)
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('const x = 42'))
    expect(copyCode).toBeEnabled()
    expect(copyCode).toHaveAttribute('data-copied')

    const copyReply = screen.getByRole('button', { name: 'Copy' })
    await userEvent.click(copyReply)
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(2))
    expect(copyReply).toBeEnabled()
  })

  it('handles a missing conversation and a list that fails to load', async () => {
    fakeApi({}, { 'GET /conversations': serverError })
    renderApp('/assistant/unknown-id')
    expect(await screen.findByText(/does not exist or was deleted/)).toBeInTheDocument()
    expect(await screen.findByText('Conversations could not be loaded.')).toBeInTheDocument()
  })
})
