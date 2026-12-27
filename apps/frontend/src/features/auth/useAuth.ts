import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

import { setUnauthorizedHandler } from '@/api/client'
import { forgetPushAddress } from '@/features/notifications/push'
import { clearDrafts } from '@/lib/drafts'

import {
  changePassword,
  fetchMe,
  fetchRegistrationOpen,
  login,
  logout,
  registerAccount,
  signOutOthers,
  updateUserSettings,
  type AuthState,
} from './api'

export const ME_KEY = ['auth', 'me'] as const
export const EXPIRED_KEY = ['auth', 'expired'] as const

/** Whose session ended by itself. Not in the query cache, which forgets it after 5 minutes. */
let lastUser: string | null = null

export function useCurrentUser() {
  return useQuery({
    queryKey: ME_KEY,
    queryFn: fetchMe,
    staleTime: 60_000,
    retry: false,
    // The settings may have been changed on another device.
    refetchOnWindowFocus: true,
  })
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
  const state = client.getQueryData<AuthState | null>(ME_KEY)
  if (state) {
    lastUser = state.user.id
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

/** Drop everything of the previous user, except the state of the session itself. */
function forgetUser(client: QueryClient): void {
  client.removeQueries({ predicate: (q) => q.queryKey[0] !== 'auth' })
  clearDrafts()
}

function useStartSession<T>(mutationFn: (input: T) => Promise<AuthState>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    onSuccess: (state) => {
      if (lastUser !== null && lastUser !== state.user.id) forgetUser(client)
      lastUser = null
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

export const useChangePassword = () => useMutation({ mutationFn: changePassword })

export const useSignOutOthers = () => useMutation({ mutationFn: signOutOthers })

export function useLogout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: logout,
    onSuccess: forgetPushAddress,
    onSettled: () => {
      forgetUser(client)
      client.setQueryData(EXPIRED_KEY, false)
      client.setQueryData(ME_KEY, null)
    },
  })
}
