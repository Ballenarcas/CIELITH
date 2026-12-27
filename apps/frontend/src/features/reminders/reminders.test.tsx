import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { fakeApi } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

async function add(text: string, at: string) {
  await userEvent.type(await screen.findByRole('textbox', { name: 'Reminder' }), text)
  fireEvent.change(screen.getByLabelText('Day and time'), { target: { value: at } })
  await userEvent.click(screen.getByRole('button', { name: 'Add' }))
}

describe('Reminders', () => {
  it('adds one and deletes it', async () => {
    const api = fakeApi()
    renderApp('/')
    expect(await screen.findByText('No reminders to come.')).toBeInTheDocument()
    await add(' Call mum ', '2030-05-01T09:30')

    const list = await screen.findByRole('list', { name: 'Reminders to come' })
    expect(list).toHaveTextContent('Call mum')
    expect(list).toHaveTextContent('1 May 2030, 09:30')
    expect(api.sent('POST', '/reminders')[0]!.body).toEqual({
      text: 'Call mum',
      at: '2030-05-01T09:30', // in the time zone of the account, which the server applies
    })
    expect(screen.getByRole('textbox', { name: 'Reminder' })).toHaveValue('')

    await userEvent.click(screen.getByRole('button', { name: 'Delete reminder: Call mum' }))
    expect(await screen.findByText('No reminders to come.')).toBeInTheDocument()
    expect(api.db.reminders).toEqual([])
  })

  it('says when the time has passed, and keeps what was written', async () => {
    fakeApi(
      {},
      {
        'POST /reminders': () =>
          Response.json({ error: { code: 'reminder_in_past', message: 'x' } }, { status: 422 }),
      },
    )
    renderApp('/')
    await add('Call mum', '2020-05-01T09:30')
    expect(await screen.findByRole('alert')).toHaveTextContent('That time has already passed.')
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Reminder' })).toHaveValue('Call mum'),
    )
  })
})
