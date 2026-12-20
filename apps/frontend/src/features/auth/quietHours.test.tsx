import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { fakeApi, invalid, serverError } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

afterEach(() => setCsrfToken(null))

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

  it('stays available when the AI settings cannot be loaded', async () => {
    fakeApi({}, { 'GET /ai/settings': serverError })
    renderApp('/settings')
    expect(await screen.findByText('Settings could not be loaded')).toBeInTheDocument()
    expect(screen.getByLabelText('Time zone')).toBeInTheDocument()
  })
})
