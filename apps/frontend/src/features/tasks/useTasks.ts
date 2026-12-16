import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  createTask,
  deleteTask,
  fetchTask,
  fetchTasks,
  updateTask,
  type Task,
  type TaskChanges,
  type TaskListParams,
  type TaskPage,
} from './api'

export const TASKS_KEY = ['tasks'] as const
const LISTS_KEY = [...TASKS_KEY, 'list'] as const

export function useTasks(params: TaskListParams) {
  return useQuery({
    queryKey: [...LISTS_KEY, params],
    queryFn: () => fetchTasks(params),
    placeholderData: keepPreviousData,
  })
}

export function useTask(id: string | null) {
  return useQuery({
    queryKey: [...TASKS_KEY, 'detail', id],
    queryFn: () => fetchTask(id ?? ''),
    enabled: id !== null,
  })
}

function useInvalidate() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: TASKS_KEY })
}

export function useCreateTask() {
  const invalidate = useInvalidate()
  return useMutation({ mutationFn: createTask, onSuccess: invalidate })
}

export function useUpdateTask() {
  const client = useQueryClient()
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: TaskChanges }) => updateTask(id, changes),
    // Show the change at once in every cached list (ticking a task feels instant),
    // then let the refetch settle ordering, filters and counts.
    onMutate: async ({ id, changes }) => {
      await client.cancelQueries({ queryKey: LISTS_KEY })
      const previous = client.getQueriesData<TaskPage>({ queryKey: LISTS_KEY })
      client.setQueriesData<TaskPage>({ queryKey: LISTS_KEY }, (page) =>
        page
          ? {
              ...page,
              items: page.items.map((task): Task =>
                task.id === id ? { ...task, ...changes } : task,
              ),
            }
          : page,
      )
      return { previous }
    },
    onError: (_error, _variables, context) => {
      for (const [key, page] of context?.previous ?? []) client.setQueryData(key, page)
    },
    onSettled: invalidate,
  })
}

export function useDeleteTask() {
  const invalidate = useInvalidate()
  return useMutation({ mutationFn: deleteTask, onSuccess: invalidate })
}
