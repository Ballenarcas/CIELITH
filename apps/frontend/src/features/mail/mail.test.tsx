import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { AUTH, aiSettings, email, fakeApi, sentReply, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

import type { MailStatus } from './api'

const READ: MailStatus = {
  set_up: true,
  checked_at: '2026-12-22T09:00:00Z',
  last_error: null,
  sorting_error: null,
  stopped: false,
  importing: false,
  import_count: null,
  import_capped: false,
}

const list = () => screen.findByRole('list', { name: 'Email' }, { timeout: 10_000 })
const subjects = async () =>
  within(await list())
    .getAllByRole('listitem')
    .map((row) => row.querySelector('.font-medium')?.textContent)

describe('email page', () => {
  it('explains how to start when there is no mailbox', async () => {
    fakeApi()
    renderApp('/mail')
    expect(await screen.findByText('No mailbox yet', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Email view' })).not.toBeInTheDocument()
  })

  it('shows everything first, filters and searches', async () => {
    const api = fakeApi({
      mailStatus: READ,
      emails: [
        email({ subject: 'Dinner', category: 'reply', urgent: true, summary: 'Asks for a day.' }),
        email({ subject: 'Win now', category: 'noise', from_name: '', from_address: '' }),
        email({ subject: '', bulk: true }),
      ],
    })
    renderApp('/mail')
    expect(await subjects()).toEqual(['Dinner', 'Win now', '(no subject)'])
    const rows = within(await list()).getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent('Ana · ana@example.com')
    expect(rows[0]).toHaveTextContent('DinnerNeeds a replyUrgentAsks for a day.')
    expect(rows[1]).toHaveTextContent(/^Unknown sender.*Noise$/)
    expect(rows[2]).toHaveTextContent(/Bulk$/)
    expect(screen.getByText(/^Last read/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Not bulk' }))
    await waitFor(async () => expect(await subjects()).toEqual(['Dinner', 'Win now']))
    await userEvent.click(screen.getByRole('button', { name: 'Needs a reply' }))
    await waitFor(async () => expect(await subjects()).toEqual(['Dinner']))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search email' }), 'win')
    expect(await screen.findByText('No matching email')).toBeInTheDocument()

    // Coming back from an email keeps the view.
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    await userEvent.click(await screen.findByRole('link', { name: /Dinner/ }))
    await userEvent.click(await screen.findByRole('link', { name: 'All email' }))
    expect(await subjects()).toEqual(['Dinner'])
    expect(screen.getByRole('button', { name: 'Needs a reply' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(api.calls.every((call) => call.method === 'GET')).toBe(true)
  })

  it('shows a hostile email only as text', async () => {
    const text = '<img src="https://evil.example/x.png"> [Pay](https://evil.example)\n**now**'
    const hostile = email({
      subject: '<b>Hi</b>',
      text,
      summary: '<a href="https://evil.example">Click</a>',
      reply_to: 'eve@evil.example',
      attachments: ['<i>invoice</i>.exe'],
      truncated: true,
    })
    fakeApi({ mailStatus: READ, emails: [hostile] })
    renderApp(`/mail/${hostile.id}`)
    const article = await screen.findByRole('article', {}, { timeout: 10_000 })
    expect(within(article).getByRole('heading', { level: 1 })).toHaveTextContent('<b>Hi</b>')
    expect(article).toHaveTextContent('<img src="https://evil.example/x.png"> [Pay]')
    expect(article).toHaveTextContent('Replies would go to another address: eve@evil.example')
    expect(article).toHaveTextContent('<i>invoice</i>.exe')
    expect(article).toHaveTextContent('longer than what is shown')
    // The only link is the page's own.
    expect(article.querySelectorAll('a[href^="http"], img, b, i, strong')).toHaveLength(0)
  })

  it('says when the text was erased and does not warn about the same address', async () => {
    const old = email({ text: null, reply_to: 'ANA@example.com' })
    fakeApi({ mailStatus: READ, emails: [old] })
    renderApp(`/mail/${old.id}`)
    expect(
      await screen.findByText(/erased 30 days after/, {}, { timeout: 10_000 }),
    ).toBeInTheDocument()
    expect(screen.queryByText(/another address/)).not.toBeInTheDocument()
  })

  it('says when an email does not exist', async () => {
    fakeApi({ mailStatus: READ })
    renderApp('/mail/nope')
    expect(await screen.findByText('Email not found', {}, { timeout: 10_000 })).toBeInTheDocument()
  })

  it('says when the inbox cannot be read and when no model sorts it', async () => {
    fakeApi({ mailStatus: { ...READ, checked_at: null, last_error: 'auth' } })
    renderApp('/mail')
    expect(await screen.findByRole('alert', {}, { timeout: 10_000 })).toHaveTextContent(
      /rejected the user name or the password.*has not been read yet/,
    )
    expect(await screen.findByRole('link', { name: 'Choose one in Settings' })).toHaveAttribute(
      'href',
      '/settings',
    )
  })

  it('says when nothing reads the inbox any more', async () => {
    fakeApi({ mailStatus: { ...READ, stopped: true } })
    renderApp('/mail')
    expect(await screen.findByRole('alert', {}, { timeout: 10_000 })).toHaveTextContent(
      /New email is not arriving.*“mail” container.*Last read/,
    )
    expect(screen.getAllByText(/Last read/)).toHaveLength(1)
  })

  it('imports older email, shows it as it arrives and says if some is left', async () => {
    const emails = [email({ subject: 'New' })]
    const api = fakeApi({ mailStatus: READ, emails })
    renderApp('/mail')
    expect(await subjects()).toEqual(['New'])
    await userEvent.click(screen.getByRole('button', { name: 'Import older email' }))
    const dialog = await screen.findByRole('dialog', { name: 'Import older email' })
    await userEvent.selectOptions(within(dialog).getByLabelText('Received in'), '30')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Import' }))
    expect(await screen.findByText(/Importing older email… 0 so far/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Import older email' })).not.toBeInTheDocument()
    expect(api.calls.find((call) => call.path === '/mail/import')?.body).toEqual({ days: 30 })

    emails.push(email({ subject: 'Old' }))
    Object.assign(api.db.mailStatus, { importing: false, import_count: 1, import_capped: true })
    expect(
      await screen.findByText(/imported: 1\. There is more/, {}, { timeout: 5_000 }),
    ).toBeInTheDocument()
    await waitFor(async () => expect(await subjects()).toEqual(['New', 'Old']))
  })

  const withModel = aiSettings({
    background_provider: 'openai',
    background_model: 'gpt-6-luna',
  })
  const draft = () => screen.findByRole('textbox', { name: 'Draft' }, { timeout: 10_000 })
  const press = async (name: string) => userEvent.click(await screen.findByRole('button', { name }))

  it('names the provider of the model that writes, not of the one that sorts', async () => {
    const one = email()
    const other = { writer_provider: 'anthropic', writer_model: 'claude-haiku-5-5' }
    fakeApi({ mailStatus: READ, emails: [one], aiSettings: { ...withModel, ...other } })
    renderApp(`/mail/${one.id}`)
    expect(await screen.findByText(/are sent to Anthropic/)).toBeInTheDocument()
  })

  it('asks a model for a draft, lets the owner edit it and asks before replacing it', async () => {
    const one = email()
    const api = fakeApi({ mailStatus: READ, emails: [one], aiSettings: withModel })
    renderApp(`/mail/${one.id}`)
    await userEvent.type(
      await screen.findByRole('textbox', { name: 'What should it say?' }, { timeout: 10_000 }),
      ' Say yes ',
    )
    expect(screen.queryByRole('textbox', { name: 'Draft' })).not.toBeInTheDocument()
    expect(screen.getByText(/are sent to OpenAI/)).toBeInTheDocument()
    await press('Write a draft')
    await waitFor(async () => expect(await draft()).toHaveValue('Written: Say yes'))
    expect(screen.getByText('Saved')).toBeInTheDocument()

    await userEvent.type(await draft(), '!')
    expect(screen.getByText('Not saved')).toBeInTheDocument()
    await press('Save draft')
    await waitFor(() => expect(one.draft?.text).toBe('Written: Say yes!'))

    await press('Write it again')
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Replace your draft?')
    await press('Cancel')
    expect(await draft()).toHaveValue('Written: Say yes!')
    expect(api.calls.filter((call) => call.method === 'POST')).toHaveLength(1)

    await press('Delete draft')
    await userEvent.click(
      within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Delete draft' }),
    )
    await waitFor(() =>
      expect(screen.queryByRole('textbox', { name: 'Draft' })).not.toBeInTheDocument(),
    )
    expect(one.draft).toBeNull()

    // The empty box only appears for whoever wants to write it by hand.
    await press('Write it yourself')
    expect(await draft()).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled()
  })

  it('does not lose what was not saved, by leaving or by a failure', async () => {
    const one = email({
      draft: { text: 'Mine', proposed: false, updated_at: '2026-12-22T09:00:00Z' },
    })
    const path = `/mail/emails/${one.id}/draft`
    fakeApi(
      { mailStatus: READ, emails: [one], aiSettings: withModel },
      { [`POST ${path}`]: serverError, [`PUT ${path}`]: serverError },
    )
    const router = renderApp(`/mail/${one.id}`)
    await userEvent.type(await draft(), ' and more')
    await press('Save draft')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(await draft()).toHaveValue('Mine and more')

    await press('Write it again')
    await press('Replace draft')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await waitFor(async () => expect(await draft()).toBeEnabled())
    expect(await draft()).toHaveValue('Mine and more')

    await userEvent.click(screen.getByRole('link', { name: 'All email' }))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Leave without saving?')
    await press('Cancel')
    expect(router.state.location.pathname).toBe(`/mail/${one.id}`)
    await userEvent.click(screen.getByRole('link', { name: 'All email' }))
    await press('Leave')
    await waitFor(() => expect(router.state.location.pathname).toBe('/mail'))
  })

  it.each([
    ['keeps', 'the same person', AUTH.user.id, 'Mine and more'],
    ['forgets', 'another person', 'u2', 'Mine'],
  ])('%s what was not saved when the session ends and %s signs in', async (_, __, id, text) => {
    const one = email({
      draft: { text: 'Mine', proposed: true, updated_at: '2026-12-22T09:00:00Z' },
    })
    let expired = false
    const unauthorized = () =>
      Response.json({ error: { code: 'not_authenticated', message: 'x' } }, { status: 401 })
    const api = fakeApi(
      { mailStatus: READ, emails: [one], aiSettings: withModel },
      {
        'GET /auth/me': () => (expired ? unauthorized() : Response.json(AUTH)),
        'POST /auth/login': () => Response.json({ ...AUTH, user: { ...AUTH.user, id } }),
        [`PUT /mail/emails/${one.id}/draft`]: () => {
          expired = true
          return unauthorized()
        },
      },
    )
    const router = renderApp(`/mail/${one.id}?q=lunch`)
    expect(await screen.findByText(/CIELITH wrote this before you asked/)).toBeInTheDocument()
    await userEvent.type(await draft(), ' and more')
    expect(screen.queryByText(/CIELITH wrote this/)).not.toBeInTheDocument()
    await press('Save draft')

    const password = await screen.findByLabelText('Password')
    await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com')
    await userEvent.type(password, 'secret-password')
    expired = false
    await press('Sign in')
    expect(await draft()).toHaveValue(text)
    expect(router.state.location.pathname + router.state.location.search).toBe(
      `/mail/${one.id}?q=lunch`,
    )
    expect(api.sent('PUT', '/mail')).toHaveLength(1) // it is not saved by itself
  })

  it.each([
    ['budget', /limit is used up/],
    ['key', /rejected the API key/],
  ] as const)('says why new email is not being sorted (%s)', async (sorting_error, reason) => {
    fakeApi({ mailStatus: { ...READ, sorting_error }, emails: [], aiSettings: withModel })
    renderApp('/mail')
    expect(await screen.findByRole('alert')).toHaveTextContent(reason)
  })

  it('keeps the list next to the open email, and searching there leaves the draft alone', async () => {
    const [one, two] = [email({ subject: 'Dinner' }), email({ subject: 'Invoice' })]
    fakeApi({ mailStatus: READ, emails: [one, two] })
    const router = renderApp(`/mail/${one.id}`)
    await userEvent.type(await draft(), 'By hand')
    expect(await screen.findByRole('link', { name: /Dinner/ })).toHaveAttribute(
      'aria-current',
      'page',
    )

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search email' }), 'inv')
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: /Dinner/ })).not.toBeInTheDocument(),
    )
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(await draft()).toHaveValue('By hand')

    await userEvent.click(screen.getByRole('link', { name: /Invoice/ }))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Leave without saving?')
    await press('Leave')
    await waitFor(() => expect(router.state.location.pathname).toBe(`/mail/${two.id}`))
    expect(router.state.location.search).toBe('?q=inv')
  })

  it('can be written by hand without a model or once the text was erased', async () => {
    const one = email()
    const old = email({ text: null })
    fakeApi({ mailStatus: READ, emails: [one, old] })
    const router = renderApp(`/mail/${one.id}`)
    expect(
      await screen.findByRole(
        'link',
        { name: 'choose the one for email in Settings' },
        { timeout: 10_000 },
      ),
    ).toBeInTheDocument()
    await userEvent.type(await draft(), 'By hand')
    await press('Save draft')
    await waitFor(() => expect(one.draft?.text).toBe('By hand'))
    await waitFor(() => expect(screen.getByText('Saved')).toBeInTheDocument())

    await act(() => router.navigate(`/mail/${old.id}`))
    await screen.findByText(/erased 30 days after/)
    expect(await draft()).toHaveValue('')
    expect(screen.queryByText(/choose the one for email/)).not.toBeInTheDocument()
  })

  const saved = { text: 'Yes!', proposed: false, updated_at: '2026-12-22T09:00:00Z' }

  it('sends only what the owner reviewed and approved', async () => {
    const one = email({ draft: saved, can_send: true, reply_to: 'other@example.net' })
    const api = fakeApi({ mailStatus: READ, emails: [one] })
    renderApp(`/mail/${one.id}`)
    await userEvent.type(await draft(), ' Friday')
    expect(screen.getByRole('button', { name: 'Review and send' })).toBeDisabled()
    await press('Save draft')
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Review and send' })).toBeEnabled(),
    )
    await press('Review and send')
    const dialog = await screen.findByRole('dialog', { name: 'Send this reply?' })
    expect(dialog).toHaveTextContent('Fromme@example.com')
    expect(dialog).toHaveTextContent('Toother@example.net')
    expect(dialog).toHaveTextContent('Re: Lunch')
    expect(within(dialog).getByRole('region', { name: 'Text' })).toHaveTextContent('Yes! Friday')
    expect(dialog).toHaveTextContent('not the sender’s (ana@example.com)')
    await press('Cancel')
    expect(api.calls.some((call) => call.method === 'POST')).toBe(false)

    await press('Review and send')
    await press('Approve and send')
    expect(await screen.findByText('Waiting to be sent…')).toBeInTheDocument()
    expect(await draft()).toBeDisabled()
    // The page follows it by itself.
    one.replies[0] = { ...one.replies[0]!, status: 'sent' }
    one.draft = null
    expect(await screen.findByText('Sent.', {}, { timeout: 5_000 })).toBeInTheDocument()
    expect(await draft()).toHaveValue('')
    expect(await draft()).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Review and send' })).not.toBeInTheDocument()
  })

  it('attaches files, shows them before sending and removes them', async () => {
    const one = email({ draft: saved, can_send: true })
    fakeApi({ mailStatus: READ, emails: [one] })
    renderApp(`/mail/${one.id}`)
    await userEvent.type(await draft(), ' Friday')
    const input = screen.getByLabelText('Files to attach')
    await userEvent.upload(input, [
      new File(['x'.repeat(1_500)], 'año “1”.pdf'),
      new File(['x'], 'b.txt'),
    ])
    const files = await screen.findByRole('list', { name: 'Files to send' })
    await waitFor(() => expect(within(files).getAllByRole('listitem')).toHaveLength(2))
    expect(files).toHaveTextContent('año “1”.pdf2 KB')
    expect(await draft()).toHaveValue('Yes! Friday') // not lost
    await press('Remove b.txt')
    await waitFor(() => expect(files).not.toHaveTextContent('b.txt'))

    await press('Save draft')
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Review and send' })).toBeEnabled(),
    )
    await press('Review and send')
    expect(await screen.findByRole('dialog')).toHaveTextContent('Filesaño “1”.pdf (2 KB)')
    await press('Approve and send')
    expect(await screen.findByRole('list', { name: 'Your replies' })).toHaveTextContent('año “1”')
    expect(screen.getByRole('button', { name: 'Attach files' })).toBeDisabled()
  })

  it('does not upload too much, and needs a mailbox that can send', async () => {
    const one = email({ files: [{ id: 'f1', name: 'big.zip', size: 14_999_999 }], can_send: true })
    const off = email()
    const api = fakeApi({ mailStatus: READ, emails: [one, off] })
    const router = renderApp(`/mail/${one.id}`)
    await draft()
    await userEvent.upload(screen.getByLabelText('Files to attach'), new File(['xx'], 'b.txt'))
    expect(await screen.findByRole('alert')).toHaveTextContent('up to 15 MB together')
    expect(api.calls.some((call) => call.method === 'POST')).toBe(false)

    await act(() => router.navigate(`/mail/${off.id}`))
    await waitFor(() => expect(screen.queryByText('big.zip')).not.toBeInTheDocument())
    await draft()
    expect(screen.queryByRole('button', { name: 'Attach files' })).not.toBeInTheDocument()
  })

  it('does not send a draft that changed after it was reviewed', async () => {
    const one = email({ draft: saved, can_send: true })
    fakeApi({ mailStatus: READ, emails: [one] })
    renderApp(`/mail/${one.id}`)
    await press('Review and send')
    await screen.findByRole('dialog', { name: 'Send this reply?' })
    one.draft = { ...saved, text: 'Changed in another tab' }
    await press('Approve and send')
    expect(await screen.findByRole('alert')).toHaveTextContent('It changed.')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(async () => expect(await draft()).toHaveValue('Changed in another tab'))
    expect(one.replies).toEqual([])
  })

  it('tells how each reply ended and warns before a possible second one', async () => {
    const one = email({
      draft: saved,
      can_send: true,
      replies: [
        sentReply({ status: 'review' }),
        sentReply({ status: 'failed', error: 'expired' }),
        sentReply({ text: null }),
      ],
    })
    fakeApi({ mailStatus: READ, emails: [one] })
    renderApp(`/mail/${one.id}`)
    const rows = within(
      await screen.findByRole('list', { name: 'Your replies' }, { timeout: 10_000 }),
    ).getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent(/^It may or may not have been sent.*Show text/)
    expect(rows[1]).toHaveTextContent(/^Not sent: the mail service did not do it/)
    expect(rows[2]).toHaveTextContent(/^Sent\.To ana@example\.com/)
    expect(rows[2]).not.toHaveTextContent('Show text')
    await press('Review and send')
    expect(await screen.findByRole('dialog')).toHaveTextContent('This would be a second one.')
  })

  it('does not ask for a model that is already chosen, and offers to retry', async () => {
    fakeApi(
      {
        mailStatus: READ,
        aiSettings: aiSettings({ background_provider: 'openai', background_model: 'gpt-6-luna' }),
      },
      { 'GET /mail/emails': serverError },
    )
    renderApp('/mail')
    expect(
      await screen.findByText('Email could not be loaded', {}, { timeout: 10_000 }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(screen.queryByText(/No model sorts/)).not.toBeInTheDocument()
  })
})
