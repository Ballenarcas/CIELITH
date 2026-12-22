import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'

import { AI_USAGE_KEY } from '@/features/ai/useAi'

import {
  approveReply,
  askForDraft,
  deleteDraft,
  fetchEmail,
  fetchEmails,
  fetchMailStatus,
  isLeaving,
  previewReply,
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
  return useQuery({
    queryKey: ['mail', 'email', id],
    queryFn: () => fetchEmail(id),
    // The owner is waiting to see their reply go.
    refetchInterval: ({ state }) => (isLeaving(state.data?.replies[0]) ? 2_000 : false),
  })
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

export const usePreviewReply = (id: string) => useMutation({ mutationFn: () => previewReply(id) })

export function useApproveReply(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (argsHash: string) => approveReply(id, argsHash),
    // Also after an error: the draft may have changed, or the answer may have been lost.
    onSettled: () => client.invalidateQueries({ queryKey: ['mail', 'email', id] }),
  })
}
