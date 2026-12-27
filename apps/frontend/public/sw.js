/* global self, caches, fetch, URL */

// Lets the installed app open without a connection and get notifications while it is closed
// (ADR 0013). It keeps the page and its logo,
// and nothing from /api: what the owner reads and writes is never stored on the device.
// The files in /assets/ need no copy here: the web server lets the browser keep them for a year.
const CACHE = 'cielith-app'
const FILES = ['/', '/logo.png']

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(FILES)))
})

self.addEventListener('fetch', (event) => {
  const { request } = event
  const { origin, pathname } = new URL(request.url)
  if (request.method !== 'GET' || origin !== self.location.origin) return
  if (pathname.startsWith('/api/')) return
  // Every address of the app is the same page.
  const file = request.mode === 'navigate' ? '/' : pathname
  if (FILES.includes(file)) event.respondWith(newest(request, file))
})

// The server only sends the kind. No sender, subject or text reaches the locked screen.
const NOTICES = {
  reminder: ['A reminder is due', '/'],
  mail: ['An email needs a reply', '/mail'],
  approval: ['A change waits for your approval', '/assistant'],
  briefing: ['Your day is ready', '/'],
  event: ['An event is about to start', '/'],
  problem: ['Something in CIELITH needs you', '/'],
}

self.addEventListener('push', (event) => {
  const kind = event.data?.text() || 'other'
  const [title, page] = NOTICES[kind] ?? ['Something waits for you', '/']
  // Two of the same kind are one notification that sounds again.
  const options = { tag: kind, renotify: true, icon: '/icon-192.png', data: page }
  event.waitUntil(self.registration.showNotification(title, options))
})

// It only opens the app: approving needs the exact action on screen.
self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  event.waitUntil(openApp(event.notification.data))
})

/** The window that is already open, left as it is: something may be half written in it. */
async function openApp(page) {
  const [open] = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
  await (open ? open.focus() : self.clients.openWindow(page))
}

/** The server's copy, or the kept one when the server cannot be reached. */
async function newest(request, file) {
  const cache = await caches.open(CACHE)
  try {
    const response = await fetch(request)
    if (response.ok) await cache.put(file, response.clone())
    return response
  } catch (error) {
    const kept = await cache.match(file)
    if (kept) return kept
    throw error
  }
}
