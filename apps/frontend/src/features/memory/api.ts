import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf, withQuery } from '@/api/query'

export const MEMORY_CONTENT_MAX = 2000

const memorySchema = z.object({
  id: z.string(),
  content: z.string(),
  pinned: z.boolean(),
  created_at: isoDateTime,
  updated_at: isoDateTime,
})
const memoryPageSchema = pageOf(memorySchema)

export type Memory = z.infer<typeof memorySchema>
export type MemoryPage = z.infer<typeof memoryPageSchema>

export interface MemoryChanges {
  content?: string
  pinned?: boolean
}

export interface MemoryListParams {
  q?: string | undefined
  limit?: number | undefined
  offset?: number | undefined
}

export async function fetchMemories(params: MemoryListParams): Promise<MemoryPage> {
  return memoryPageSchema.parse(await apiFetch<unknown>(withQuery('/memories', { ...params })))
}

export async function createMemory(changes: MemoryChanges & { content: string }): Promise<Memory> {
  return memorySchema.parse(
    await apiFetch<unknown>('/memories', { method: 'POST', body: JSON.stringify(changes) }),
  )
}

export async function updateMemory(id: string, changes: MemoryChanges): Promise<Memory> {
  return memorySchema.parse(
    await apiFetch<unknown>(`/memories/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  )
}

export async function deleteMemory(id: string): Promise<void> {
  await apiFetch<void>(`/memories/${encodeURIComponent(id)}`, { method: 'DELETE' })
}
