import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { serviceWorker } from '@/lib/serviceWorker'

const pushStatusSchema = z.object({ public_key: z.string().nullable() })

/** Whether this browser gets notifications with the app closed, or why it cannot. */
export type PushState = 'on' | 'off' | 'windows_app' | 'unsupported' | 'no_key' | 'blocked'

async function fetchPublicKey(): Promise<string | null> {
  return pushStatusSchema.parse(await apiFetch<unknown>('/push')).public_key
}

async function pushManager(): Promise<PushManager | null> {
  // Safari on iOS only has them once the app is on the Home Screen.
  if (!('Notification' in window)) return null
  return (await serviceWorker)?.pushManager ?? null
}

function madeWith(subscription: PushSubscription, publicKey: string): boolean {
  const key = subscription.options.applicationServerKey
  if (!key) return false
  const text = btoa(String.fromCharCode(...new Uint8Array(key)))
  return text.replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '') === publicKey
}

async function saveAddress(subscription: PushSubscription): Promise<void> {
  const { endpoint, keys } = subscription.toJSON()
  await apiFetch<void>('/push/device', {
    method: 'PUT',
    body: JSON.stringify({ endpoint, p256dh: keys?.['p256dh'], auth: keys?.['auth'] }),
  })
}

export async function fetchPushState(): Promise<PushState> {
  // It has no Web Push: it asks the server itself (apps/windows).
  if ('cielithWindows' in window) return 'windows_app'
  const manager = await pushManager()
  if (!manager) return 'unsupported'
  const publicKey = await fetchPublicKey()
  if (!publicKey) return 'no_key'
  if (Notification.permission === 'denied') return 'blocked'
  const subscription = await manager.getSubscription()
  // One made with an earlier key of the server gets nothing.
  if (!subscription || !madeWith(subscription, publicKey)) return 'off'
  // Again, because the browser can change it, and a new session has to own it.
  await saveAddress(subscription)
  return 'on'
}

export async function turnPushOn(): Promise<void> {
  // First: browsers only ask right after a click. A refusal is shown by the next state.
  if ((await Notification.requestPermission()) !== 'granted') return
  const [manager, applicationServerKey] = await Promise.all([pushManager(), fetchPublicKey()])
  if (!manager || !applicationServerKey) return
  await (await manager.getSubscription())?.unsubscribe()
  await saveAddress(await manager.subscribe({ userVisibleOnly: true, applicationServerKey }))
}

export async function turnPushOff(): Promise<void> {
  await apiFetch<void>('/push/device', { method: 'DELETE' })
  await (await (await pushManager())?.getSubscription())?.unsubscribe()
}

/** After signing out, when the server has already deleted the address. Nobody waits for it. */
export function forgetPushAddress(): void {
  void pushManager()
    .then((manager) => manager?.getSubscription())
    .then((subscription) => subscription?.unsubscribe())
    .catch(() => undefined)
}
