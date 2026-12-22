import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { aiSettings, email, fakeApi, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

import type { MailStatus } from './api'

const READ: MailStatus = { set_up: true, checked_at: '2026-12-22T09:00:00Z', last_error: null }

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
    expect(rows[0]).toHaveTextContent('Asks for a day.Needs a replyUrgent')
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
    fakeApi({ mailStatus: { set_up: true, checked_at: null, last_error: 'auth' } })
    renderApp('/mail')
    expect(await screen.findByRole('alert', {}, { timeout: 10_000 })).toHaveTextContent(
      /rejected the user name or the password.*has not been read yet/,
    )
    expect(await screen.findByRole('link', { name: 'Choose one in Settings' })).toHaveAttribute(
      'href',
      '/settings',
    )
  })

  const withModel = aiSettings({
    background_provider: 'openai',
    background_model: 'gpt-6-luna',
  })
  const draft = () => screen.findByRole('textbox', { name: 'Draft' }, { timeout: 10_000 })
  const press = async (name: string) => userEvent.click(await screen.findByRole('button', { name }))

  it('asks a model for a draft, lets the owner edit it and asks before replacing it', async () => {
    const one = email()
    const api = fakeApi({ mailStatus: READ, emails: [one], aiSettings: withModel })
    renderApp(`/mail/${one.id}`)
    expect(await draft()).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled()
    await userEvent.type(
      await screen.findByRole('textbox', { name: 'What should it say?' }),
      ' Say yes ',
    )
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
    await waitFor(async () => expect(await draft()).toHaveValue(''))
    expect(one.draft).toBeNull()
  })

  it('does not lose what was not saved, by leaving or by a failure', async () => {
    const one = email({ draft: { text: 'Mine', updated_at: '2026-12-22T09:00:00Z' } })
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
