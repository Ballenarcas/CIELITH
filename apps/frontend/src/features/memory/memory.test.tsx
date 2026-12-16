import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { conversation, fakeApi, memory, message } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

const list = () => screen.findByRole('list', { name: 'Memories' })

describe('memory page', () => {
  it('lists memories pinned first and searches them', async () => {
    const api = fakeApi({
      memories: [
        memory({ content: 'Old unpinned detail', pinned: false }),
        memory({ content: 'Prefers answers in Spanish' }),
      ],
    })
    renderApp('/memory')

    const items = within(await list()).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('Prefers answers in Spanish')
    expect(items[0]).toHaveTextContent('Used in conversations')
    expect(items[1]).toHaveTextContent('Not used in conversations')

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search memories' }), 'spanish')
    await waitFor(() =>
      expect(
        within(screen.getByRole('list', { name: 'Memories' })).getAllByRole('listitem'),
      ).toHaveLength(1),
    )
    expect(api.sent('GET', '/memories').at(-1)?.url.searchParams.get('q')).toBe('spanish')

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search memories' }), 'zzz')
    expect(await screen.findByText('No matching memories')).toBeInTheDocument()
  })

  it('creates pinned and unpinned memories', async () => {
    const api = fakeApi()
    renderApp('/memory')
    expect(await screen.findByText('No memories yet')).toBeInTheDocument()

    const box = screen.getByRole('textbox', { name: 'New memory' })
    const save = screen.getByRole('button', { name: 'Save memory' })
    expect(save).toBeDisabled()
    await userEvent.type(box, '  Plays the cello  ')
    await userEvent.click(save)
    await waitFor(() => expect(api.sent('POST', '/memories')).toHaveLength(1))
    expect(api.sent('POST', '/memories')[0]?.body).toEqual({
      content: 'Plays the cello',
      pinned: true,
    })
    expect(await within(await list()).findByText('Plays the cello')).toBeInTheDocument()
    expect(box).toHaveValue('')

    await userEvent.type(box, 'Background only')
    await userEvent.click(screen.getByRole('checkbox', { name: 'Use in conversations' }))
    await userEvent.click(save)
    await waitFor(() => expect(api.sent('POST', '/memories')).toHaveLength(2))
    expect(api.sent('POST', '/memories')[1]?.body).toEqual({
      content: 'Background only',
      pinned: false,
    })
  })

  it('pins, edits and deletes a memory', async () => {
    const saved = memory({ content: 'Lives in Valencia' })
    const api = fakeApi({ memories: [saved] })
    renderApp('/memory')
    const item = within(await list()).getByRole('listitem')

    await userEvent.click(within(item).getByRole('button', { name: 'Unpin' }))
    await waitFor(() => expect(api.sent('PATCH', `/memories/${saved.id}`)).toHaveLength(1))
    expect(api.sent('PATCH', `/memories/${saved.id}`)[0]?.body).toEqual({ pinned: false })
    expect(await within(item).findByRole('button', { name: 'Pin' })).toBeInTheDocument()

    await userEvent.click(within(item).getByRole('button', { name: 'Edit' }))
    const editor = within(item).getByRole('textbox', { name: 'Edit memory' })
    await userEvent.clear(editor)
    await userEvent.type(editor, 'Lives in Madrid')
    await userEvent.click(within(item).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.sent('PATCH', `/memories/${saved.id}`)).toHaveLength(2))
    expect(api.sent('PATCH', `/memories/${saved.id}`)[1]?.body).toEqual({
      content: 'Lives in Madrid',
    })
    expect(await within(item).findByText('Lives in Madrid')).toBeInTheDocument()

    await userEvent.click(within(item).getByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Delete this memory?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete memory' }))
    await waitFor(() => expect(api.sent('DELETE', `/memories/${saved.id}`)).toHaveLength(1))
    expect(await screen.findByText('No memories yet')).toBeInTheDocument()
  })
})

describe('save to memory from the chat', () => {
  it('saves a message only when the user clicks', async () => {
    const chat = conversation({ title: 'Plans' })
    const long = 'x'.repeat(2001)
    const api = fakeApi({
      conversations: [chat],
      messages: [
        message({ conversation_id: chat.id, role: 'user', content: 'I play the cello' }),
        message({ conversation_id: chat.id, role: 'assistant', content: long }),
      ],
    })
    renderApp(`/assistant/${chat.id}`)

    const thread = await screen.findByRole('list', { name: 'Messages' }, { timeout: 10_000 })
    const [question, answer] = within(thread).getAllByRole('listitem')
    expect(api.sent('POST', '/memories')).toHaveLength(0) // nothing is saved on its own
    expect(within(answer!).getByRole('button', { name: 'Save to memory' })).toBeDisabled()

    await userEvent.click(within(question!).getByRole('button', { name: 'Save to memory' }))
    expect(await within(question!).findByText('Saved to memory')).toBeInTheDocument()
    expect(api.sent('POST', '/memories').map((c) => c.body)).toEqual([
      { content: 'I play the cello' },
    ])
    expect(api.db.memories).toHaveLength(1)
  })
})
