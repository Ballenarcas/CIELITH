import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { fakeApi, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

const DAY = { items: [], emails: 0, calendar_failed: false, calendar_incomplete: false }

function open(day: object) {
  fakeApi({}, { 'GET /briefing': () => Response.json({ ...DAY, ...day }) })
  renderApp('/')
}

describe('Also today', () => {
  it('lists events and reminders with their time, and links to the email', async () => {
    open({
      items: [
        { kind: 'event', time: null, text: 'Holiday' },
        { kind: 'reminder', time: '18:00', text: 'Call mum' },
      ],
      emails: 2,
    })
    const section = await screen.findByRole('region', { name: 'Also today' })
    const rows = within(section).getAllByRole('listitem')
    expect(rows.map((row) => row.textContent)).toEqual([
      'All dayHoliday',
      '18:00Call mum',
      '2 new emails need a reply',
    ])
    expect(within(section).getByLabelText('Reminder')).toBeInTheDocument()
    expect(within(section).getByRole('link')).toHaveAttribute('href', '/mail')
  })

  it('is not there when the day has nothing else', async () => {
    open({})
    await screen.findByText('You are clear for today')
    expect(screen.queryByRole('region', { name: 'Also today' })).not.toBeInTheDocument()
  })

  it('says when the calendar could not be read, or may be missing something', async () => {
    open({ calendar_failed: true, calendar_incomplete: true })
    expect(await screen.findByText('Your calendar could not be read.')).toBeInTheDocument()
  })

  it('says when it could not be loaded, and the tasks are still there', async () => {
    fakeApi({}, { 'GET /briefing': serverError })
    renderApp('/')
    expect(await screen.findByText(/could not be loaded/)).toBeInTheDocument()
    expect(await screen.findByText('You are clear for today')).toBeInTheDocument()
  })
})

describe('Daily briefing', () => {
  it('is off until a time is saved, and can be turned off', async () => {
    const api = fakeApi()
    renderApp('/settings')
    const box = await screen.findByRole('checkbox', { name: 'Send me a briefing every day' })
    const save = screen.getByRole('button', { name: 'Save briefing' })
    expect(box).not.toBeChecked()
    expect(save).toBeDisabled()

    await userEvent.click(box)
    fireEvent.change(screen.getByLabelText('Time'), { target: { value: '07:45' } })
    await userEvent.click(save)
    await waitFor(() =>
      expect(api.sent('PATCH', '/settings')[0]?.body).toEqual({ briefing_at: '07:45' }),
    )
    expect(await screen.findByText('Saved')).toBeInTheDocument()

    await userEvent.click(box)
    await userEvent.click(save)
    await waitFor(() =>
      expect(api.sent('PATCH', '/settings')[1]?.body).toEqual({ briefing_at: null }),
    )
  })
})
