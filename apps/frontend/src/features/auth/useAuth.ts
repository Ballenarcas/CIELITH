import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

import { setUnauthorizedHandler } from '@/api/client'
import { forgetPushAddress } from '@/features/notifications/push'

import {
  fetchMe,
  fetchRegistrationOpen,
  login,
  logout,
  registerAccount,
  updateUserSettings,
  type AuthState,
} from './api'

export const ME_KEY = ['auth', 'me'] as const
export const EXPIRED_KEY = ['auth', 'expired'] as const

export function useCurrentUser() {
  return useQuery({ queryKey: ME_KEY, queryFn: fetchMe, staleTime: 60_000, retry: false })
}

export function useSessionExpired(): boolean {
  const { data } = useQuery({
    queryKey: EXPIRED_KEY,
    queryFn: () => false,
    initialData: false,
    staleTime: Infinity,
  })
  return data
}

/** Treat any "not authenticated" API response as an expired session. */
export function useSessionExpiryHandler(): void {
  const client = useQueryClient()
  useEffect(() => {
    setUnauthorizedHandler(() => markExpired(client))
    return () => setUnauthorizedHandler(null)
  }, [client])
}

function markExpired(client: QueryClient): void {
  if (client.getQueryData<AuthState | null>(ME_KEY)) {
    client.setQueryData(EXPIRED_KEY, true)
    client.setQueryData(ME_KEY, null)
  }
}

/** Whether the server accepts new accounts. */
export function useRegistrationOpen(): boolean {
  const { data } = useQuery({
    queryKey: ['auth', 'registration'],
    queryFn: fetchRegistrationOpen,
    retry: false,
  })
  return data ?? false
}

function useStartSession<T>(mutationFn: (input: T) => Promise<AuthState>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    onSuccess: (state) => {
      client.setQueryData(EXPIRED_KEY, false)
      client.setQueryData(ME_KEY, state)
    },
  })
}

export function useLogin() {
  return useStartSession(login)
}

export function useRegister() {
  return useStartSession(registerAccount)
}

export function useUpdateUserSettings() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: updateUserSettings,
    onSuccess: (settings) =>
      client.setQueryData<AuthState | null>(ME_KEY, (state) => state && { ...state, settings }),
  })
}

export function useLogout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: logout,
    onSuccess: forgetPushAddress,
    onSettled: () => {
      // Drop everything cached for the previous user, except auth state itself.
      client.removeQueries({ predicate: (q) => q.queryKey[0] !== 'auth' })
      client.setQueryData(EXPIRED_KEY, false)
      client.setQueryData(ME_KEY, null)
    },
  })
}
