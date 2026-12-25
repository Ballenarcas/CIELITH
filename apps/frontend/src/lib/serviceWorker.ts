/**
 * The service worker of the installed app, or null where there is none. Not in development: it
 * would keep serving an old page. Without HTTPS browsers do not offer it.
 */
export const serviceWorker: Promise<ServiceWorkerRegistration | null> =
  import.meta.env.PROD && 'serviceWorker' in navigator
    ? navigator.serviceWorker.register('/sw.js').catch(() => null)
    : Promise.resolve(null)
