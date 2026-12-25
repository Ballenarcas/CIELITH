import { vi } from 'vitest'

import code from '../../public/sw.js?raw'

type Listener = (event: Record<string, unknown>) => void

const page = 'https://cielith.example'

/** Runs public/sw.js with a fake cache and network, and returns what it does with a request. */
function start(network: () => Promise<Response> = () => Promise.reject(new TypeError())) {
  const kept = new Map<string, Response>()
  const cache = {
    addAll: () => Promise.resolve(),
    put: (key: string, value: Response) => Promise.resolve(void kept.set(key, value)),
    match: (key: string) => Promise.resolve(kept.get(key)),
  }
  const listeners: Record<string, Listener> = {}
  const windows: { focus: () => Promise<void> }[] = []
  const openWindow = vi.fn(() => Promise.resolve())
  const showNotification = vi.fn(() => Promise.resolve())
  const self = {
    location: { origin: page },
    clients: { matchAll: () => Promise.resolve(windows), openWindow },
    registration: { showNotification },
    addEventListener: (type: string, listener: Listener) => (listeners[type] = listener),
  }
  new Function('self', 'caches', 'fetch', code)(self, { open: async () => cache }, network)

  const request = (path: string, init: { method?: string; mode?: string } = {}) => {
    let answer: Promise<Response> | undefined
    listeners['fetch']?.({
      request: { url: new URL(path, page).href, method: 'GET', mode: 'cors', ...init },
      respondWith: (response: Promise<Response>) => (answer = response),
    })
    return answer // undefined: left to the browser
  }
  const push = (kind: string | null) =>
    listeners['push']?.({ data: kind === null ? null : { text: () => kind }, waitUntil: () => {} })
  const touch = async (data: string) => {
    const close = vi.fn()
    let work: Promise<void> | undefined
    listeners['notificationclick']?.({
      notification: { data, close },
      waitUntil: (promise: Promise<void>) => (work = promise),
    })
    await work
    expect(close).toHaveBeenCalled()
  }
  return { kept, request, push, touch, windows, openWindow, showNotification }
}

describe('service worker', () => {
  it('never touches the API, other sites or anything but reads', () => {
    const { kept, request } = start(() => Promise.resolve(new Response('private')))
    expect(request('/api/v1/memories')).toBeUndefined()
    // A file opened in its own tab is a navigation too.
    expect(request('/api/v1/mail/attachments/1', { mode: 'navigate' })).toBeUndefined()
    expect(request('https://other.example/', { mode: 'navigate' })).toBeUndefined()
    expect(request('/', { method: 'POST', mode: 'navigate' })).toBeUndefined()
    expect(request('/assets/index-abc.js')).toBeUndefined()
    expect(kept.size).toBe(0)
  })

  it('opens any page from the kept copy only when the server cannot be reached', async () => {
    let online = true
    const { kept, request } = start(() =>
      online ? Promise.resolve(new Response('app')) : Promise.reject(new TypeError('offline')),
    )
    await request('/tasks?q=dentist', { mode: 'navigate' })
    expect([...kept.keys()]).toEqual(['/']) // not the address, which can hold a search
    online = false
    const answer = await request('/memory', { mode: 'navigate' })
    expect(await answer?.text()).toBe('app')
  })

  it('does not keep an error page', async () => {
    const { kept, request } = start(() =>
      Promise.resolve(new Response('bad gateway', { status: 502 })),
    )
    expect((await request('/', { mode: 'navigate' }))?.status).toBe(502)
    expect(kept.size).toBe(0)
  })

  it('shows what kind of thing waits, and something for a kind it does not know', () => {
    const { push, showNotification } = start()
    push('mail')
    expect(showNotification).toHaveBeenLastCalledWith(
      'An email needs a reply',
      expect.objectContaining({ tag: 'mail', data: '/mail' }),
    )
    for (const kind of ['something new', null]) {
      push(kind)
      expect(showNotification).toHaveBeenLastCalledWith(
        'Something waits for you',
        expect.objectContaining({ data: '/' }),
      )
    }
  })

  it('opens the app when touched, or shows the window that is already open as it is', async () => {
    const { touch, windows, openWindow } = start()
    await touch('/mail')
    expect(openWindow).toHaveBeenCalledWith('/mail')
    const focus = vi.fn(() => Promise.resolve())
    windows.push({ focus })
    await touch('/')
    expect(focus).toHaveBeenCalled()
    expect(openWindow).toHaveBeenCalledTimes(1)
  })
})
