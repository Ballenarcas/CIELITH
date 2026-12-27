import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf } from '@/api/query'

/** The same limit as the server. */
export const REMINDER_MAX_LENGTH = 200

const reminderSchema = z.object({ id: z.string(), text: z.string(), remind_at: isoDateTime })
export type Reminder = z.infer<typeof reminderSchema>

const reminderPage = pageOf(reminderSchema)

/** Those still to come, soonest first. */
export async function fetchReminders() {
  return reminderPage.parse(await apiFetch<unknown>('/reminders'))
}

/** `at`: YYYY-MM-DDTHH:MM in the time zone of the account. */
export async function createReminder(reminder: { text: string; at: string }): Promise<Reminder> {
  const init = { method: 'POST', body: JSON.stringify(reminder) }
  return reminderSchema.parse(await apiFetch<unknown>('/reminders', init))
}

export async function deleteReminder(id: string): Promise<void> {
  await apiFetch<void>(`/reminders/${encodeURIComponent(id)}`, { method: 'DELETE' })
}
