import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { fetchAiSettings, fetchUsage, updateAiSettings } from './api'

export const AI_SETTINGS_KEY = ['ai', 'settings'] as const
export const AI_USAGE_KEY = ['ai', 'usage'] as const

export function useAiSettings() {
  return useQuery({
    queryKey: AI_SETTINGS_KEY,
    queryFn: fetchAiSettings,
    // They may have been changed on another device.
    refetchOnWindowFocus: true,
  })
}

export function useAiUsage() {
  return useQuery({ queryKey: AI_USAGE_KEY, queryFn: fetchUsage })
}

export function useUpdateAiSettings() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: updateAiSettings,
    onSuccess: (settings) => {
      client.setQueryData(AI_SETTINGS_KEY, settings)
      // The budget and the cap live in the usage summary too.
      return client.invalidateQueries({ queryKey: AI_USAGE_KEY })
    },
  })
}
