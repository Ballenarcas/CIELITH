import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf } from '@/api/query'

const notificationSchema = z.object({
  id: z.string(),
  kind: z.string(),
  text: z.string(),
  /** The page of the app where the owner sees to it. */
  link: z
    .string()
    .regex(/^\/(?!\/)/)
    .nullable(),
  created_at: isoDateTime,
  read_at: isoDateTime.nullable(),
})
const notificationPageSchema = pageOf(notificationSchema).extend({ unread: z.number() })

export type Notification = z.infer<typeof notificationSchema>

/** The first page: unread notices first, then the newest. */
export async function fetchNotifications() {
  return notificationPageSchema.parse(await apiFetch<unknown>('/notifications'))
}

/** Every one until `until`, also those that did not fit in the first page. */
export async function markAllNotificationsRead(until: string): Promise<void> {
  const init = { method: 'POST', body: JSON.stringify({ until }) }
  await apiFetch<void>('/notifications/read-all', init)
}

export async function markNotificationsRead(ids: string[]): Promise<void> {
  await apiFetch<void>('/notifications/read', { method: 'POST', body: JSON.stringify({ ids }) })
}
