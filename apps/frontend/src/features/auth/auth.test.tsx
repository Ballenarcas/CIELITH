import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'

import { setCsrfToken } from '@/api/client'
import { routes } from '@/routes'

import { useSessionExpiryHandler } from './useAuth'

const AUTH = {
  user: { id: 'u1', email: 'me@example.com', display_name: 'Ada' },
  settings: {
    timezone: 'UTC',
    locale: 'en',
    quiet_start: null,
    quiet_end: null,
    briefing_at: null,
    event_notice_minutes: 15,
  },
  csrf_token: 'csrf-1',
}
const unauthorized = () =>
  Response.json(
    { error: { code: 'not_authenticated', message: 'Authentication required.' } },
    { status: 401 },
  )

type Handler = (init?: RequestInit) => Response
function mockApi(handlers: Record<string, Handler>) {
  const fn = vi.fn((url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url.replace('/api/v1', '')}`
    const handler = handlers[key]
    return Promise.resolve(
      handler ? handler(init) : Response.json({ status: 'ok', database: 'up' }),
    )
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

function Expiry() {
  useSessionExpiryHandler()
  return null
}

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <QueryClientProvider client={client}>
      <Expiry />
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { router, client }
}

afterEach(() => setCsrfToken(null))

describe('protected routes', () => {
  it('shows a loading state, then redirects anonymous users to /login', async () => {
    mockApi({ 'GET /auth/me': unauthorized })
    const { router } = renderAt('/')
    expect(screen.getByRole('status')).toHaveTextContent('Loading')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/login')
  })

  it('renders the app for an authenticated user', async () => {
    mockApi({ 'GET /auth/me': () => Response.json(AUTH) })
    renderAt('/')
    expect(await screen.findByText('Ada')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument()
  })

  it('offers a retry when the server cannot be reached', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('down'))),
    )
    renderAt('/')
    expect(await screen.findByText('Unable to reach the server.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

describe('login', () => {
  it('validates fields before calling the API', async () => {
    const fetchMock = mockApi({ 'GET /auth/me': unauthorized })
    renderAt('/login')
    await userEvent.click(await screen.findByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Enter your email.')).toBeInTheDocument()
    expect(screen.getByText('Enter your password.')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
  })

  it('logs in and redirects to the app', async () => {
    const fetchMock = mockApi({
      'GET /auth/me': unauthorized,
      'POST /auth/login': () => Response.json(AUTH),
    })
    const { router } = renderAt('/login')
    await userEvent.type(await screen.findByLabelText('Email'), 'me@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'secret-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Ada')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/')
    const loginCall = fetchMock.mock.calls.find(([url]) => url.endsWith('/auth/login'))
    expect(JSON.parse(String(loginCall?.[1]?.body))).toEqual({
      email: 'me@example.com',
      password: 'secret-password',
    })
    expect(loginCall?.[1]?.credentials).toBe('same-origin')
  })

  it('shows a generic error for invalid credentials', async () => {
    mockApi({
      'GET /auth/me': unauthorized,
      'POST /auth/login': () =>
        Response.json(
          { error: { code: 'invalid_credentials', message: 'Invalid email or password.' } },
          { status: 401 },
        ),
    })
    renderAt('/login')
    await userEvent.type(await screen.findByLabelText('Email'), 'me@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'wrong')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Invalid email or password.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('disables the button while submitting', async () => {
    mockApi({
      'GET /auth/me': unauthorized,
      'POST /auth/login': () => new Response(null),
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) =>
        url.endsWith('/auth/me')
          ? Promise.resolve(unauthorized())
          : new Promise<Response>(() => {}),
      ),
    )
    renderAt('/login')
    await userEvent.type(await screen.findByLabelText('Email'), 'me@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('button', { name: 'Signing in…' })).toBeDisabled()
  })
})

describe('registration', () => {
  const open = () => Response.json({ open: true })

  async function openForm() {
    await userEvent.click(await screen.findByRole('button', { name: 'Create an account' }))
  }

  async function fill(password: string) {
    await userEvent.type(screen.getByLabelText('Name'), 'Ada')
    await userEvent.type(screen.getByLabelText('Email'), 'me@example.com')
    await userEvent.type(screen.getByLabelText('Password'), password)
    await userEvent.type(screen.getByLabelText('Registration code'), 'invite-code-for-tests')
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }))
  }

  it('is not offered when the server has it closed', async () => {
    const fetchMock = mockApi({
      'GET /auth/me': unauthorized,
      'GET /auth/registration': () => Response.json({ open: false }),
    })
    renderAt('/login')
    await screen.findByRole('button', { name: 'Sign in' })
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/auth/registration'))).toBe(true),
    )
    expect(screen.queryByRole('button', { name: 'Create an account' })).not.toBeInTheDocument()
  })

  it('creates an account and enters the app', async () => {
    const fetchMock = mockApi({
      'GET /auth/me': unauthorized,
      'GET /auth/registration': open,
      'POST /auth/register': () => Response.json(AUTH, { status: 201 }),
    })
    const { router } = renderAt('/login')
    await openForm()
    await fill('a long password')
    expect(await screen.findByText('Ada')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/')
    const call = fetchMock.mock.calls.find(([url]) => url.endsWith('/auth/register'))
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      display_name: 'Ada',
      email: 'me@example.com',
      password: 'a long password',
      code: 'invite-code-for-tests',
    })
  })

  it('rejects a short password before calling the API', async () => {
    const fetchMock = mockApi({ 'GET /auth/me': unauthorized, 'GET /auth/registration': open })
    renderAt('/login')
    await openForm()
    await fill('short')
    expect(await screen.findByText('Use at least 12 characters.')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
  })

  it('explains a wrong registration code', async () => {
    mockApi({
      'GET /auth/me': unauthorized,
      'GET /auth/registration': open,
      'POST /auth/register': () =>
        Response.json(
          { error: { code: 'invalid_registration_code', message: 'Invalid registration code.' } },
          { status: 403 },
        ),
    })
    renderAt('/login')
    await openForm()
    await fill('a long password')
    expect(await screen.findByText('Invalid registration code.')).toBeInTheDocument()
  })
})

describe('logout and expiry', () => {
  it('logout sends the CSRF token and returns to /login', async () => {
    let calls = 0
    const fetchMock = mockApi({
      'GET /auth/me': () => (calls++ === 0 ? Response.json(AUTH) : unauthorized()),
      'POST /auth/logout': () => new Response(null, { status: 204 }),
    })
    const { router } = renderAt('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    const call = fetchMock.mock.calls.find(([url]) => url.endsWith('/auth/logout'))
    expect((call?.[1]?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-1')
  })

  it('sends the user to /login with a notice when the session expires mid-use', async () => {
    mockApi({
      'GET /auth/me': () => Response.json(AUTH),
      'GET /health': unauthorized,
    })
    const { router } = renderAt('/')
    await screen.findByText('Ada')
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(
      await screen.findByText('Your session has expired. Please sign in again.'),
    ).toBeInTheDocument()
  })
})
