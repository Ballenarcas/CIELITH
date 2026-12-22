import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf, withQuery } from '@/api/query'

const activitySchema = z.object({
  seq: z.number().int(),
  actor: z.enum(['assistant', 'owner']),
  action: z.string(),
  outcome: z.string(),
  provenance: z.string(),
  entity: z.string().nullable(),
  label: z.string().nullable(),
  created_at: isoDateTime,
})
export type Activity = z.infer<typeof activitySchema>

const activityPage = pageOf(activitySchema)

export async function fetchActivity(offset: number) {
  return activityPage.parse(await apiFetch<unknown>(withQuery('/ai/activity', { offset })))
}

/** Whether the whole log still matches its hashes. */
export async function checkActivity(): Promise<boolean> {
  return z.object({ intact: z.boolean() }).parse(await apiFetch<unknown>('/ai/activity/check'))
    .intact
}
