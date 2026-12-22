import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { activity, fakeApi } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

const list = () => screen.findByRole('list', { name: 'Activity' }, { timeout: 10_000 })

describe('activity page', () => {
  it('tells what happened in words, with a mark after the calendar was read', async () => {
    fakeApi({
      activity: [
        activity({ seq: 9, actor: 'owner', action: 'undo', label: 'Pay rent' }),
        activity({ seq: 8, action: 'delete_task', label: 'Pay rent' }),
        activity({ seq: 7, actor: 'owner', action: 'delete_task', outcome: 'approved' }),
        activity({ seq: 6, action: 'delete_task', outcome: 'proposed', label: null }),
        activity({ seq: 5, actor: 'owner', outcome: 'denied', provenance: 'calendar' }),
        activity({ seq: 4, actor: 'owner', outcome: 'expired', provenance: 'calendar+email' }),
        activity({ seq: 3, actor: 'owner', outcome: 'blocked' }),
        activity({ seq: 2, action: 'update_memory', outcome: 'failed', label: 'Likes tea' }),
        activity({ seq: 1, action: 'create_reminder', label: '<b>Stretch</b>' }),
        activity({ seq: 0, action: 'send_email', label: 'Lunch' }),
        activity({ seq: -1, action: 'send_email', outcome: 'unknown', label: 'Lunch' }),
      ],
    })
    renderApp('/activity')
    const rows = within(await list()).getAllByRole('listitem')
    expect(rows.map((row) => row.firstChild?.textContent)).toEqual([
      'You undid a change to task “Pay rent”',
      'Deleted task “Pay rent”',
      'You approved: delete task “Buy milk”',
      'Asked to delete task',
      'You rejected: create task “Buy milk”',
      'You decided too late: create task “Buy milk”',
      'Stopped, because it was not what you were shown: create task “Buy milk”',
      'Approved, but it could not be done: update memory “Likes tea”',
      'Created reminder “<b>Stretch</b>”',
      'Sent email “Lunch”',
      'Approved, but nobody knows if it was done: send email “Lunch”',
    ])
    expect(screen.getAllByText('After reading your calendar')).toHaveLength(1)
    expect(rows[4]).toHaveTextContent('After reading your calendar')
    expect(rows[5]).toHaveTextContent('After reading your calendar and email')
    expect(await screen.findByText(/^Log intact/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show older' })).not.toBeInTheDocument()
  })

  it('loads older entries on request, without repeating one', async () => {
    const all = Array.from({ length: 60 }, (_, i) => activity({ seq: 60 - i, label: `T${60 - i}` }))
    fakeApi({ activity: all })
    renderApp('/activity')
    expect(within(await list()).getAllByRole('listitem')).toHaveLength(50)
    all.unshift(activity({ seq: 61, label: 'T61' })) // written while the page is open
    await userEvent.click(screen.getByRole('button', { name: 'Show older' }))
    expect(await screen.findByText('Created task “T1”')).toBeInTheDocument()
    expect(within(await list()).getAllByRole('listitem')).toHaveLength(60)
    expect(screen.queryByRole('button', { name: 'Show older' })).not.toBeInTheDocument()
  })

  it('warns when the log was altered', async () => {
    fakeApi({ activity: [activity({ seq: 1 })], logIntact: false })
    renderApp('/activity')
    expect(await screen.findByRole('alert', {}, { timeout: 10_000 })).toHaveTextContent(
      'an entry was altered or removed',
    )
    expect(screen.queryByText(/^Log intact/)).not.toBeInTheDocument()
  })

  it('says so when there is nothing yet, and never calls a failed check intact', async () => {
    fakeApi({}, { 'GET /ai/activity/check': () => new Response(null, { status: 500 }) })
    renderApp('/activity')
    expect(await screen.findByText('No activity yet', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(
      await screen.findByText('The log could not be checked.', {}, { timeout: 5_000 }),
    ).toBeInTheDocument()
  })
})
