import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf, withQuery } from '@/api/query'

export const TASK_STATUSES = ['todo', 'in_progress', 'done'] as const
export const TASK_PRIORITIES = ['low', 'medium', 'high'] as const
export type TaskStatus = (typeof TASK_STATUSES)[number]
export type TaskPriority = (typeof TASK_PRIORITIES)[number]

export const STATUS_LABELS: Record<TaskStatus, string> = {
  todo: 'To do',
  in_progress: 'In progress',
  done: 'Done',
}
export const PRIORITY_LABELS: Record<TaskPriority, string> = {
  low: 'Low',
  medium: 'Medium',
  high: 'High',
}

const day = z.iso.date()

const taskSchema = z.object({
  id: z.string(),
  title: z.string(),
  description: z.string().nullable(),
  status: z.enum(TASK_STATUSES),
  priority: z.enum(TASK_PRIORITIES),
  due_date: day.nullable(),
  completed_at: isoDateTime.nullable(),
  created_at: isoDateTime,
  updated_at: isoDateTime,
})
export type Task = z.infer<typeof taskSchema>

const taskPageSchema = pageOf(taskSchema)
export type TaskPage = z.infer<typeof taskPageSchema>

export const taskInputSchema = z.object({
  title: z.string().trim().min(1, 'Give the task a title.').max(200, 'Use at most 200 characters.'),
  description: z.string().trim().max(4000, 'Use at most 4000 characters.'),
  status: z.enum(TASK_STATUSES),
  priority: z.enum(TASK_PRIORITIES),
  due_date: z.union([day, z.literal('')]),
})
export type TaskInput = z.infer<typeof taskInputSchema>

/** What the API accepts on create and (partially) on update. */
export interface TaskChanges {
  title?: string
  description?: string | null
  status?: TaskStatus
  priority?: TaskPriority
  due_date?: string | null
}

export function toChanges(input: TaskInput): Required<TaskChanges> {
  return {
    title: input.title,
    description: input.description || null,
    status: input.status,
    priority: input.priority,
    due_date: input.due_date || null,
  }
}

export interface TaskListParams {
  status?: TaskStatus | undefined
  open?: boolean | undefined
  due_from?: string | undefined
  due_to?: string | undefined
  /** Also those in progress, whatever their date. */
  or_in_progress?: boolean | undefined
  q?: string | undefined
  limit?: number | undefined
  offset?: number | undefined
}

export async function fetchTasks(params: TaskListParams): Promise<TaskPage> {
  return taskPageSchema.parse(await apiFetch<unknown>(withQuery('/tasks', { ...params })))
}

export async function fetchTask(id: string): Promise<Task> {
  return taskSchema.parse(await apiFetch<unknown>(`/tasks/${encodeURIComponent(id)}`))
}

export async function createTask(changes: TaskChanges & { title: string }): Promise<Task> {
  return taskSchema.parse(
    await apiFetch<unknown>('/tasks', { method: 'POST', body: JSON.stringify(changes) }),
  )
}

export async function updateTask(id: string, changes: TaskChanges): Promise<Task> {
  return taskSchema.parse(
    await apiFetch<unknown>(`/tasks/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  )
}

export async function deleteTask(id: string): Promise<void> {
  await apiFetch<void>(`/tasks/${encodeURIComponent(id)}`, { method: 'DELETE' })
}
