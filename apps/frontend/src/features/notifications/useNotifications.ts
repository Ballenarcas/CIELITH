import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { fetchNotifications, markAllNotificationsRead, markNotificationsRead } from './api'
import { fetchPushState, turnPushOff, turnPushOn } from './push'

const NOTIFICATIONS_KEY = ['notifications'] as const
const PUSH_KEY = ['push'] as const

/** Asks every 30 seconds while the page is visible, and at once when it becomes visible. */
export function useNotifications() {
  return useQuery({
    queryKey: NOTIFICATIONS_KEY,
    queryFn: fetchNotifications,
    refetchInterval: 30_000,
    refetchOnWindowFocus: true,
  })
}

function useMarkRead<V>(mutationFn: (what: V) => Promise<void>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    onSuccess: () => client.invalidateQueries({ queryKey: NOTIFICATIONS_KEY }),
  })
}

export const useMarkNotificationsRead = () => useMarkRead(markNotificationsRead)
export const useMarkAllNotificationsRead = () => useMarkRead(markAllNotificationsRead)

/** Asked each time the app opens, which also tells the server the current address. */
export function usePush() {
  return useQuery({
    queryKey: PUSH_KEY,
    queryFn: fetchPushState,
    staleTime: Infinity,
    refetchOnMount: 'always',
  })
}

export function useSwitchPush() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (on: boolean) => (on ? turnPushOn() : turnPushOff()),
    onSettled: () => client.invalidateQueries({ queryKey: PUSH_KEY }),
  })
}
