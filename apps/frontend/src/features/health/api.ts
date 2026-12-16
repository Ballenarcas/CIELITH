import { z } from 'zod'

import { apiFetch } from '@/api/client'

const healthSchema = z.object({
  status: z.enum(['ok', 'degraded']),
  database: z.enum(['up', 'down']),
})

export type Health = z.infer<typeof healthSchema>

export async function fetchHealth(): Promise<Health> {
  return healthSchema.parse(await apiFetch<unknown>('/health'))
}
