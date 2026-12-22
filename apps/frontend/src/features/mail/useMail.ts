import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'

import { AI_USAGE_KEY } from '@/features/ai/useAi'

import {
  askForDraft,
  deleteDraft,
  fetchEmail,
  fetchEmails,
  fetchMailStatus,
  saveDraft,
  type Draft,
  type EmailDetail,
  type EmailListParams,
} from './api'

export function useMailStatus() {
  return useQuery({ queryKey: ['mail', 'status'], queryFn: fetchMailStatus })
}

export function useEmails(params: EmailListParams) {
  return useInfiniteQuery({
    queryKey: ['mail', 'list', params],
    queryFn: ({ pageParam }) => fetchEmails(params, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => {
      const next = last.offset + last.items.length
      return last.items.length > 0 && next < last.total ? next : undefined
    },
    // One that arrives between two pages moves the rest down, so one can come twice.
    select: ({ pages }) => [
      ...new Map(pages.flatMap((page) => page.items).map((item) => [item.id, item])).values(),
    ],
    placeholderData: keepPreviousData,
  })
}

export function useEmail(id: string) {
  return useQuery({ queryKey: ['mail', 'email', id], queryFn: () => fetchEmail(id) })
}

function useDraftMutation<V>(id: string, mutationFn: (variables: V) => Promise<Draft | null>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    onSuccess: (draft) =>
      client.setQueryData<EmailDetail>(
        ['mail', 'email', id],
        (email) => email && { ...email, draft },
      ),
    onSettled: () => client.invalidateQueries({ queryKey: AI_USAGE_KEY }),
  })
}

export const useAskForDraft = (id: string) =>
  useDraftMutation(id, (instructions: string) => askForDraft(id, instructions))

export const useSaveDraft = (id: string) =>
  useDraftMutation(id, (text: string) => saveDraft(id, text))

export const useDeleteDraft = (id: string) => useDraftMutation<void>(id, () => deleteDraft(id))
