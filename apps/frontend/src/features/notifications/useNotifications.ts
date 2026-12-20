import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { fetchNotifications, markNotificationsRead } from './api'

const NOTIFICATIONS_KEY = ['notifications'] as const

/** Asks every 30 seconds while the page is visible, and at once when it becomes visible. */
export function useNotifications() {
  return useQuery({
    queryKey: NOTIFICATIONS_KEY,
    queryFn: fetchNotifications,
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  })
}

export function useMarkNotificationsRead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: markNotificationsRead,
    onSuccess: () => client.invalidateQueries({ queryKey: NOTIFICATIONS_KEY }),
  })
}
