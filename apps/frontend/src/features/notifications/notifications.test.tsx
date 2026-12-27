import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { email, fakeApi, notification, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

describe('notification bell', () => {
  it('counts the unread notices, shows them and marks them as read', async () => {
    const api = fakeApi({
      notifications: [
        notification({ text: 'Call mum', created_at: '2026-11-03T17:00:00Z' }),
        notification({ text: 'Water the plants', created_at: '2026-11-03T16:00:00Z' }),
        notification({ text: 'Old one', read_at: '2026-11-02T09:00:00Z' }),
      ],
    })
    renderApp('/')

    await userEvent.click(await screen.findByRole('button', { name: 'Notifications, 2 unread' }))
    const dialog = screen.getByRole('dialog', { name: 'Notifications' })
    const [first, , third] = within(dialog).getAllByRole('listitem')
    expect(first).toHaveTextContent('Unread: Call mum')
    expect(first).toHaveTextContent('3 Nov 2026, 17:00') // the account's zone and locale
    expect(third).not.toHaveTextContent('Unread')

    await userEvent.click(within(dialog).getByRole('button', { name: 'Mark all as read' }))
    await waitFor(() =>
      expect(within(dialog).queryByRole('button', { name: 'Mark all as read' })).toBeNull(),
    )
    expect(api.sent('POST', '/notifications/read-all')[0]!.body).toEqual({
      until: '2026-11-03T17:00:00Z', // one that has just arrived stays unread
    })
    expect(screen.getByRole('button', { name: 'Notifications', hidden: true })).toBeInTheDocument()
  })

  it('opens the page of a notice, which is then read', async () => {
    const one = email({ subject: 'Dinner' })
    const api = fakeApi({
      emails: [one],
      notifications: [notification({ text: 'An email needs a reply', link: `/mail/${one.id}` })],
    })
    const router = renderApp('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Notifications, 1 unread' }))
    await userEvent.click(screen.getByRole('link', { name: 'An email needs a reply' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/mail/${one.id}`)
    await waitFor(() => expect(api.db.notifications[0]!.read_at).not.toBeNull())
    expect(api.sent('POST', '/notifications/read')[0]!.body).toEqual({
      ids: [api.db.notifications[0]!.id],
    })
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
