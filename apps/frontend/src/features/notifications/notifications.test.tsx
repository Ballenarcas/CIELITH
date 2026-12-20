import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { fakeApi, notification, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

describe('notification bell', () => {
  it('counts the unread notices, shows them and marks them as read', async () => {
    const api = fakeApi({
      notifications: [
        notification({ text: 'Call mum', created_at: '2026-11-03T17:00:00Z' }),
        notification({ text: 'Old one', read_at: '2026-11-02T09:00:00Z' }),
      ],
    })
    renderApp('/')

    await userEvent.click(await screen.findByRole('button', { name: 'Notifications, 1 unread' }))
    const dialog = screen.getByRole('dialog', { name: 'Notifications' })
    const [first, second] = within(dialog).getAllByRole('listitem')
    expect(first).toHaveTextContent('Unread: Call mum')
    expect(first).toHaveTextContent('3 Nov 2026, 17:00') // the account's zone and locale
    expect(second).not.toHaveTextContent('Unread')

    await userEvent.click(within(dialog).getByRole('button', { name: 'Mark as read' }))
    await waitFor(() =>
      expect(within(dialog).queryByRole('button', { name: 'Mark as read' })).toBeNull(),
    )
    expect(api.sent('POST', '/notifications/read')[0]!.body).toEqual({
      ids: [api.db.notifications[0]!.id],
    })
    expect(screen.getByRole('button', { name: 'Notifications', hidden: true })).toBeInTheDocument()
  })

  it('says when there is nothing, and when the notices cannot be loaded', async () => {
    fakeApi()
    renderApp('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Notifications' }))
    expect(await screen.findByText(/Nothing yet/)).toBeInTheDocument()
    cleanup()

    fakeApi({}, { 'GET /notifications': serverError })
    renderApp('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Notifications' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be updated')
    expect(screen.queryByText(/Nothing yet/)).not.toBeInTheDocument()
  })
})
