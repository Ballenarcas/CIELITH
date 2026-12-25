/* global self, caches, fetch, URL */

// Lets the installed app open without a connection (ADR 0013). It keeps the page and its logo,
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
