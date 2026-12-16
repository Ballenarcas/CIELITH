import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  createMemory,
  deleteMemory,
  fetchMemories,
  updateMemory,
  type MemoryChanges,
  type MemoryListParams,
} from './api'

export const MEMORIES_KEY = ['memories'] as const

export function useMemories(params: MemoryListParams) {
  return useQuery({
    queryKey: [...MEMORIES_KEY, 'list', params],
    queryFn: () => fetchMemories(params),
    placeholderData: keepPreviousData,
  })
}

function useInvalidating<T, V>(mutationFn: (variables: V) => Promise<T>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    onSuccess: () => client.invalidateQueries({ queryKey: MEMORIES_KEY }),
  })
}

export const useCreateMemory = () => useInvalidating(createMemory)

export const useUpdateMemory = () =>
  useInvalidating(({ id, changes }: { id: string; changes: MemoryChanges }) =>
    updateMemory(id, changes),
  )

export const useDeleteMemory = () => useInvalidating(deleteMemory)
