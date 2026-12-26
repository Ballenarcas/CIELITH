import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'

import { setCsrfToken } from '@/api/client'
import { fakeApi } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

const worker = vi.hoisted(() => ({ current: null as unknown }))
vi.mock('@/lib/serviceWorker', () => ({
  get serviceWorker() {
    return Promise.resolve(worker.current)
  },
}))

afterEach(() => {
  worker.current = null
  setCsrfToken(null)
})

const PUBLIC_KEY = 'BP_-' // of bytes 04 ff fe

/** A browser with push, and the address it holds, if any. */
function browser(permission: NotificationPermission = 'default', keyInUse?: number[]) {
  const subscription = (key: number[]) => ({
    options: { applicationServerKey: new Uint8Array(key).buffer },
    toJSON: () => ({ endpoint: 'https://push.example/1', keys: { p256dh: 'pub', auth: 'sec' } }),
    unsubscribe: vi.fn(() => {
      held = null
      return Promise.resolve(true)
    }),
  })
  let held = keyInUse ? subscription(keyInUse) : null
  const first = held
  const subscribe = vi.fn(() => {
    held = subscription([4, 255, 254])
    return Promise.resolve(held)
  })
  worker.current = {
    pushManager: { getSubscription: () => Promise.resolve(held), subscribe },
  }
  const notification = {
    permission,
    requestPermission: vi.fn(() => Promise.resolve((notification.permission = answer.permission))),
  }
  const answer = { permission: 'granted' as NotificationPermission }
  vi.stubGlobal('Notification', notification)
  return { subscribe, first, answer, holds: () => held !== null }
}

function server(publicKey: string | null = PUBLIC_KEY) {
  const done = () => new Response(null, { status: 204 })
  return fakeApi(
    {},
    {
      'GET /push': () => Response.json({ public_key: publicKey }),
      'PUT /push/device': done,
      'DELETE /push/device': done,
      'POST /auth/logout': done,
    },
  )
}

const SAVED = { endpoint: 'https://push.example/1', p256dh: 'pub', auth: 'sec' }

describe('Notifications on this device', () => {
  it('are off until the owner turns them on, and can be turned off', async () => {
    const { subscribe, holds } = browser()
    const api = server()
    renderApp('/settings')

    await userEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
    await screen.findByRole('button', { name: 'Turn off' })
    expect(subscribe).toHaveBeenCalledWith({
      userVisibleOnly: true,
      applicationServerKey: PUBLIC_KEY,
    })
    expect(api.sent('PUT', '/push/device')[0]).toMatchObject({ body: SAVED, csrf: 'csrf-1' })

    await userEvent.click(screen.getByRole('button', { name: 'Turn off' }))
    await screen.findByRole('button', { name: 'Turn on' })
    expect(api.sent('DELETE', '/push/device')).toHaveLength(1)
    expect(holds()).toBe(false)
  })

  it('tells the server the address again on any page, for the new session', async () => {
    browser('granted', [4, 255, 254])
    const api = server()
    renderApp('/tasks')
    await waitFor(() => expect(api.sent('PUT', '/push/device')[0]).toMatchObject({ body: SAVED }))
  })

  it('are off, and replaced when turned on, if the server changed its key', async () => {
    const { first } = browser('granted', [4, 1, 2])
    const api = server()
    renderApp('/settings')
    await userEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
    await screen.findByRole('button', { name: 'Turn off' })
    expect(first?.unsubscribe).toHaveBeenCalled()
    expect(api.sent('PUT', '/push/device').length).toBeGreaterThan(0)
  })

  it('says why when they cannot be turned on', async () => {
    server()
    renderApp('/settings')
    expect(await screen.findByText(/add CIELITH to the Home Screen/)).toBeInTheDocument()
  })

  it('leaves them to the Windows app, which cannot register', async () => {
    vi.stubGlobal('cielithWindows', true)
    const { subscribe } = browser()
    server()
    renderApp('/settings')
    expect(await screen.findByText(/icon next to the clock/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Turn on' })).not.toBeInTheDocument()
    expect(subscribe).not.toHaveBeenCalled()
  })

  it('says when the server has no key', async () => {
    browser()
    server(null)
    renderApp('/settings')
    expect(await screen.findByText(/needs PUSH_PRIVATE_KEY/)).toBeInTheDocument()
  })

  it('says when the owner blocked them, and sends nothing', async () => {
    const { answer, subscribe } = browser()
    answer.permission = 'denied'
    const api = server()
    renderApp('/settings')
    await userEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
    expect(await screen.findByText(/You blocked them/)).toBeInTheDocument()
    expect(subscribe).not.toHaveBeenCalled()
    expect(api.sent('PUT', '/push/device')).toEqual([])
  })

  it('end in the browser too when the owner signs out', async () => {
    const { holds } = browser('granted', [4, 255, 254])
    server()
    renderApp('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(holds()).toBe(false))
  })
})
