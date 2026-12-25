import { z } from 'zod'

import { apiFetch } from '@/api/client'

const briefingSchema = z.object({
  items: z.array(
    z.object({
      kind: z.enum(['event', 'reminder']),
      /** HH:MM in the user's time zone; null if it lasts all day or began before today. */
      time: z.string().nullable(),
      text: z.string(),
    }),
  ),
  emails: z.number(),
  calendar_failed: z.boolean(),
  calendar_incomplete: z.boolean(),
})

export async function fetchBriefing() {
  return briefingSchema.parse(await apiFetch<unknown>('/briefing'))
}
