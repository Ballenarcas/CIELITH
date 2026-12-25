import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useEffect, useRef } from 'react'

import { AI_USAGE_KEY } from '@/features/ai/useAi'

import {
  addFile,
  approveReply,
  askForDraft,
  deleteDraft,
  fetchEmail,
  fetchEmails,
  fetchMailStatus,
  FILES_MAX_BYTES,
  formatSize,
  importEmail,
  isLeaving,
  previewReply,
  removeFile,
  saveDraft,
  type Draft,
  type EmailDetail,
  type EmailListParams,
} from './api'

export function useMailStatus() {
  const client = useQueryClient()
  const status = useQuery({
    queryKey: ['mail', 'status'],
    queryFn: fetchMailStatus,
    refetchInterval: ({ state }) => (state.data?.importing ? 2_000 : 60_000),
  })
  // The list grows with the import.
  const count = status.data?.import_count
  const shown = useRef(count)
  useEffect(() => {
    if (shown.current !== undefined && shown.current !== count) {
      void client.invalidateQueries({ queryKey: ['mail', 'list'] })
    }
    shown.current = count
  }, [client, count])
  return status
}

export function useImportEmail() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: importEmail,
    onSuccess: (status) => client.setQueryData(['mail', 'status'], status),
  })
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
    refetchInterval: 60_000,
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
        // Deleting the draft deletes its files too.
        (email) => email && { ...email, draft, ...(draft === null && { files: [] }) },
      ),
    onSettled: () => client.invalidateQueries({ queryKey: AI_USAGE_KEY }),
  })
}

export const useAskForDraft = (id: string) =>
  useDraftMutation(id, (instructions: string) => askForDraft(id, instructions))

export const useSaveDraft = (id: string) =>
  useDraftMutation(id, (text: string) => saveDraft(id, text))

export const useDeleteDraft = (id: string) => useDraftMutation<void>(id, () => deleteDraft(id))

function useFileMutation<V>(id: string, mutationFn: (variables: V) => Promise<void>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn,
    // Also after an error: some of the files may have been added.
    onSettled: () => client.invalidateQueries({ queryKey: ['mail', 'email', id] }),
  })
}

export const useAddFiles = (id: string) =>
  useFileMutation(id, async ({ present, chosen }: { present: number; chosen: File[] }) => {
    // Before anything is uploaded; the server checks it again.
    if (chosen.reduce((total, file) => total + file.size, present) > FILES_MAX_BYTES) {
      const limit = formatSize(FILES_MAX_BYTES)
      throw new Error(`The files of a reply can take up to ${limit} together.`)
    }
    for (const file of chosen) await addFile(id, file)
  })

export const useRemoveFile = (id: string) =>
  useFileMutation(id, (fileId: string) => removeFile(id, fileId))

export const usePreviewReply = (id: string) => useMutation({ mutationFn: () => previewReply(id) })

export function useApproveReply(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (argsHash: string) => approveReply(id, argsHash),
    // Also after an error: the draft may have changed, or the answer may have been lost.
    onSettled: () => client.invalidateQueries({ queryKey: ['mail', 'email', id] }),
  })
}
