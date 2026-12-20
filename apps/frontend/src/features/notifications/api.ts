import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf } from '@/api/query'

const notificationSchema = z.object({
  id: z.string(),
  kind: z.string(),
  text: z.string(),
  created_at: isoDateTime,
  read_at: isoDateTime.nullable(),
})
const notificationPageSchema = pageOf(notificationSchema).extend({ unread: z.number() })

export type Notification = z.infer<typeof notificationSchema>

/** The first page: unread notices first, then the newest. */
export async function fetchNotifications() {
  return notificationPageSchema.parse(await apiFetch<unknown>('/notifications'))
}

export async function markNotificationsRead(ids: string[]): Promise<void> {
  await apiFetch<void>('/notifications/read', { method: 'POST', body: JSON.stringify({ ids }) })
}
