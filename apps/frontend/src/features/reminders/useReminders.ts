import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createReminder, deleteReminder, fetchReminders } from './api'

export const REMINDERS_KEY = ['reminders'] as const
/** The day at a glance, which lists the reminders of today too. */
export const BRIEFING_KEY = ['briefing'] as const

export function useReminders() {
  // One that is delivered leaves the list by itself.
  return useQuery({ queryKey: REMINDERS_KEY, queryFn: fetchReminders, refetchInterval: 60_000 })
}

function useReminderMutation<V, R>(mutationFn: (variables: V) => Promise<R>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    // Also after an error: it may have been delivered or deleted elsewhere.
    onSettled: () =>
      Promise.all(
        [REMINDERS_KEY, BRIEFING_KEY].map((queryKey) => client.invalidateQueries({ queryKey })),
      ),
  })
}

export const useCreateReminder = () => useReminderMutation(createReminder)
export const useDeleteReminder = () => useReminderMutation(deleteReminder)
