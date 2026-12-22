import { screen, waitFor, within } from '@testing-library/react'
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
    expect(article.querySelectorAll('a, img, b, i, strong')).toHaveLength(0)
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
