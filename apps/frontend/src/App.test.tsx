import { render, screen } from '@testing-library/react'

import { fakeApi, serverError } from '@/test/fakeApi'

import App from './App'

describe('App', () => {
  it('renders the overview when signed in, and says nothing while all works', async () => {
    fakeApi()
    render(<App />)
    expect(
      await screen.findByRole('heading', { level: 1, name: /Welcome back, Ada Lovelace/ }),
    ).toBeInTheDocument()
    expect(await screen.findByText('You are clear for today')).toBeInTheDocument()
    expect(screen.queryByText('Backend unavailable')).not.toBeInTheDocument()
  })

  it('shows an offline state when the backend is unreachable', async () => {
    fakeApi({}, { 'GET /health': serverError })
    render(<App />)
    expect(
      await screen.findByText('Backend unavailable', {}, { timeout: 4000 }),
    ).toBeInTheDocument()
  })
})
