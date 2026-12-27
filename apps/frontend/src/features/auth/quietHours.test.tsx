import { focusManager } from '@tanstack/react-query'
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { fakeApi, invalid, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

describe('Notices before an event', () => {
  it('changes how long before, or turns them off', async () => {
    const api = fakeApi()
    renderApp('/settings')
    const before = await screen.findByLabelText('Tell me before an event')
    expect(before).toHaveValue('15')
    await userEvent.selectOptions(before, '30')
    await waitFor(() => expect(before).toHaveValue('30'))
    await waitFor(() => expect(before).toBeEnabled())
    await userEvent.selectOptions(before, 'Never')
    await waitFor(() =>
      expect(api.sent('PATCH', '/settings').map((call) => call.body)).toEqual([
        { event_notice_minutes: 30 },
        { event_notice_minutes: null },
      ]),
    )
  })
})

describe('Account', () => {
  const fill = async (current: string, next: string) => {
    await userEvent.type(await screen.findByLabelText('Current password'), current)
    await userEvent.type(screen.getByLabelText('New password'), next)
    await userEvent.click(screen.getByRole('button', { name: 'Change password' }))
  }

  it('changes the password', async () => {
    const api = fakeApi()
    renderApp('/settings')
    await fill('secret-password', 'a long password')
    expect(await screen.findByText('Password changed')).toBeInTheDocument()
    expect(screen.getByLabelText('Current password')).toHaveValue('')
    expect(api.sent('POST', '/auth/password')[0]).toMatchObject({
      body: { current: 'secret-password', new: 'a long password' },
      csrf: 'csrf-1',
    })
  })

  it('says when the current password is wrong, and keeps the session', async () => {
    fakeApi(
      {},
      {
        'POST /auth/password': () =>
          Response.json(
            { error: { code: 'wrong_password', message: 'The current password is not right.' } },
            { status: 422 },
          ),
      },
    )
    renderApp('/settings')
    await fill('not my password', 'a long password')
    expect(await screen.findByRole('alert')).toHaveTextContent('current password is not right')
    expect(screen.getByRole('button', { name: 'Change password' })).toBeEnabled()
  })

  it('signs out the other devices', async () => {
    const api = fakeApi()
    renderApp('/settings')
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out my other devices' }))
    expect(await screen.findByText('Only this device is signed in')).toBeInTheDocument()
    expect(api.sent('POST', '/auth/sign-out-others')).toHaveLength(1)
  })
})

describe('Quiet hours', () => {
  it('turns them on in another time zone, and off again', async () => {
    const api = fakeApi()
    renderApp('/settings')

    const zone = await screen.findByLabelText('Time zone')
    expect(zone).toHaveValue('UTC') // even if the browser does not list it
    expect(screen.queryByLabelText('From')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save quiet hours' })).toBeDisabled()

    await userEvent.selectOptions(zone, 'Europe/Madrid')
    await userEvent.click(screen.getByRole('checkbox', { name: /Keep quiet hours/ }))
    fireEvent.change(screen.getByLabelText('Until'), { target: { value: '07:30' } })
    await userEvent.click(screen.getByRole('button', { name: 'Save quiet hours' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/settings')[0]).toMatchObject({
        body: { timezone: 'Europe/Madrid', quiet_start: '22:00', quiet_end: '07:30' },
        csrf: 'csrf-1',
      }),
    )
    expect(await screen.findByText('Saved')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save quiet hours' })).toBeDisabled()
    expect(screen.getByLabelText('Until')).toHaveValue('07:30')

    await userEvent.click(screen.getByRole('checkbox', { name: /Keep quiet hours/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Save quiet hours' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/settings')[1]?.body).toMatchObject({
        quiet_start: null,
        quiet_end: null,
      }),
    )
  })

  it('refuses the same start and end, and reports a rejected change', async () => {
    fakeApi({}, { 'PATCH /settings': invalid })
    renderApp('/settings')

    await userEvent.click(await screen.findByRole('checkbox', { name: /Keep quiet hours/ }))
    fireEvent.change(screen.getByLabelText('Until'), { target: { value: '22:00' } })
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a different end time.')
    expect(screen.getByRole('button', { name: 'Save quiet hours' })).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Until'), { target: { value: '06:00' } })
    await userEvent.click(screen.getByRole('button', { name: 'Save quiet hours' }))
    expect(await screen.findByText(/That value is not allowed/)).toBeInTheDocument()
  })

  it('follows a value changed on another device, which an old form does not bring back', async () => {
    const api = fakeApi()
    renderApp('/settings')
    await userEvent.selectOptions(await screen.findByLabelText('Time zone'), 'Europe/Madrid')
    api.db.settings = { ...api.db.settings, quiet_start: '23:00', quiet_end: '07:00' }
    const later = Date.now() + 61_000
    const clock = vi.spyOn(Date, 'now').mockReturnValue(later)
    await act(async () => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
      await Promise.resolve() // the query client looks a moment later
    })
    clock.mockRestore()
    await waitFor(() => expect(screen.getByLabelText('From')).toHaveValue('23:00'))
    expect(screen.getByLabelText('Time zone')).toHaveValue('Europe/Madrid') // still being edited
    await userEvent.click(screen.getByRole('button', { name: 'Save quiet hours' }))
    await waitFor(() =>
      expect(api.sent('PATCH', '/settings')[0]?.body).toEqual({
        timezone: 'Europe/Madrid',
        quiet_start: '23:00',
        quiet_end: '07:00',
      }),
    )
  })

  it('stays available when the AI settings cannot be loaded', async () => {
    fakeApi({}, { 'GET /ai/settings': serverError })
    renderApp('/settings')
    expect(await screen.findByText('Settings could not be loaded')).toBeInTheDocument()
    expect(screen.getByLabelText('Time zone')).toBeInTheDocument()
  })
})
