// Runs before the page. Gives it the parts of a browser that Android's WebView does not have:
// notifications, Web Push and keeping the screen on. And keeps Android out of a call. The page needs no change for the app.
;(() => {
  const app = window.cielithApp
  if (!app || window.top !== window) return

  const waiting = new Map()
  let last = 0
  app.onmessage = ({ data }) => {
    const { id, value } = JSON.parse(data)
    waiting.get(id)?.(value ?? null)
    waiting.delete(id)
  }
  const ask = (what, value) =>
    new Promise((resolve) => {
      waiting.set(++last, resolve)
      app.postMessage(JSON.stringify({ id: last, what, value }))
    })

  let permission = 'default'
  const refresh = async () => (permission = await ask('permission'))
  void refresh()
  // The owner may have changed it in the settings of the phone.
  document.addEventListener('visibilitychange', () => document.hidden || void refresh())

  window.Notification = class {
    static get permission() {
      return permission
    }
    static async requestPermission() {
      return (permission = await ask('requestPermission'))
    }
  }

  const bytes = (text) =>
    Uint8Array.from(atob(text.replaceAll('-', '+').replaceAll('_', '/')), (c) => c.charCodeAt(0))
      .buffer

  const subscription = ({ endpoint, p256dh, auth, key }) => ({
    endpoint,
    options: { userVisibleOnly: true, applicationServerKey: bytes(key) },
    toJSON: () => ({ endpoint, keys: { p256dh, auth } }),
    unsubscribe: () => ask('unsubscribe').then(() => true),
  })

  const pushManager = {
    async getSubscription() {
      const found = await ask('subscription')
      return found && subscription(found)
    },
    async subscribe({ applicationServerKey }) {
      const made = await ask('subscribe', applicationServerKey)
      if (!made) throw new DOMException('The phone could not register.', 'AbortError')
      return subscription(made)
    },
  }
  Object.defineProperty(ServiceWorkerRegistration.prototype, 'pushManager', {
    get: () => pushManager,
  })

  // With echo cancellation Android behaves as in a call: the voice sounds low and like a
  // telephone. The page already tells its own voice by how loud it comes back.
  const devices = navigator.mediaDevices
  const open = devices?.getUserMedia.bind(devices)
  if (open)
    devices.getUserMedia = ({ audio, ...rest }) =>
      open({
        ...rest,
        audio: audio && {
          noiseSuppression: true,
          autoGainControl: true,
          ...audio,
          echoCancellation: false,
        },
      })

  if (!navigator.wakeLock) {
    Object.defineProperty(navigator, 'wakeLock', {
      value: {
        async request() {
          await ask('awake', 'on')
          return { release: () => ask('awake', 'off') }
        },
      },
    })
  }
})()
