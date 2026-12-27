import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { createContext, use, useCallback, useEffect, useRef, useState } from 'react'

import { ApiError } from '@/api/client'
import { AI_USAGE_KEY } from '@/features/ai/useAi'
import { MEMORIES_KEY } from '@/features/memory/useMemories'
import { BRIEFING_KEY, REMINDERS_KEY } from '@/features/reminders/useReminders'
import { TASKS_KEY } from '@/features/tasks/useTasks'

import {
  createConversation,
  decideApproval,
  deleteConversation,
  fetchActions,
  fetchApprovals,
  fetchConversations,
  fetchMessages,
  renameConversation,
  streamReply,
  undoAction,
  type Action,
  type Approval,
  type Conversation,
  type Message,
} from './api'

export const CONVERSATIONS_KEY = ['conversations'] as const
const LIST_KEY = [...CONVERSATIONS_KEY, 'list'] as const
const messagesKey = (id: string) => [...CONVERSATIONS_KEY, id, 'messages'] as const

export function useConversations() {
  return useQuery({ queryKey: LIST_KEY, queryFn: fetchConversations })
}

const actionsKey = (id: string) => ['ai', 'actions', id] as const
const approvalsKey = (id: string) => ['ai', 'approvals', id] as const

/** Assistant writes change items, so every list that shows them is refreshed. */
function refreshLists(client: QueryClient) {
  for (const queryKey of [TASKS_KEY, MEMORIES_KEY, REMINDERS_KEY, BRIEFING_KEY, ['search']]) {
    void client.invalidateQueries({ queryKey })
  }
}

export function useActions(conversationId: string | undefined) {
  return useQuery({
    queryKey: actionsKey(conversationId ?? ''),
    queryFn: () => fetchActions(conversationId ?? ''),
    enabled: conversationId !== undefined,
  })
}

export function useUndoAction() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: undoAction,
    onSuccess: (done) => {
      client.setQueryData<Action[]>(actionsKey(done.conversation_id), (list) =>
        list?.map((a) => (a.id === done.id ? done : a)),
      )
      refreshLists(client)
    },
    onError: (error) => {
      // 409: undone elsewhere or changed since; refetch so the card shows the real state.
      if (error instanceof ApiError && error.status === 409) {
        void client.invalidateQueries({ queryKey: ['ai', 'actions'] })
      }
    },
  })
}

export function useApprovals(conversationId: string | undefined) {
  return useQuery({
    queryKey: approvalsKey(conversationId ?? ''),
    queryFn: () => fetchApprovals(conversationId ?? ''),
    enabled: conversationId !== undefined,
  })
}

export function useDecideApproval() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ approval, decision }: { approval: Approval; decision: 'approve' | 'deny' }) =>
      decideApproval(approval, decision),
    // Also after an error: it may be decided elsewhere, expired, or done with the answer lost.
    onSettled: (_result, _error, { approval }) => {
      refreshLists(client)
      return Promise.all([
        client.invalidateQueries({ queryKey: actionsKey(approval.conversation_id) }),
        client.invalidateQueries({ queryKey: approvalsKey(approval.conversation_id) }),
      ])
    },
  })
}

export function useMessages(conversationId: string | undefined) {
  return useQuery({
    queryKey: messagesKey(conversationId ?? ''),
    queryFn: () => fetchMessages(conversationId ?? ''),
    enabled: conversationId !== undefined,
  })
}

export function useCreateConversation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: createConversation,
    onSuccess: (conversation) => {
      client.setQueryData(messagesKey(conversation.id), [])
      return client.invalidateQueries({ queryKey: LIST_KEY })
    },
  })
}

export function useRenameConversation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) => renameConversation(id, title),
    onSuccess: () => client.invalidateQueries({ queryKey: LIST_KEY }),
  })
}

export function useDeleteConversation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: deleteConversation,
    onSuccess: (_result, id) => {
      client.removeQueries({ queryKey: messagesKey(id) })
      return client.invalidateQueries({ queryKey: LIST_KEY })
    },
  })
}

export interface ChatError {
  message: string
  /** True when answering the stored question again is safe and may succeed. */
  canRetry: boolean
  /** The server refused before storing the message, so the text should come back. */
  restoreDraft: boolean
  code: string
}

export interface ChatStream {
  /** The conversation a reply is being generated for, if any. */
  conversationId: string | null
  /** The user's message, shown until the server confirms it was stored. */
  pending: string | null
  /** The reply received so far. */
  text: string
  isStreaming: boolean
  error: ChatError | null
  /** Returns false when the request was refused and nothing was sent. */
  send: (
    conversationId: string,
    content: string | null,
    /** `spoken`: nobody read it first. `onText`: each piece of the answer. */
    options?: { spoken?: boolean; onText?: (piece: string) => void },
  ) => Promise<boolean>
  stop: () => void
}

function describe(error: unknown): ChatError {
  if (error instanceof ApiError) {
    const refused = { canRetry: false, restoreDraft: true, code: error.code ?? 'error' }
    if (error.status === 0) {
      return { ...refused, message: 'Unable to reach the server. Check your connection.' }
    }
    // Budget, missing API key, rate limit, busy: the server's explanation is the useful one.
    return { ...refused, message: error.message }
  }
  return {
    message: 'The connection was lost while the reply was being generated.',
    canRetry: true,
    restoreDraft: false,
    code: 'connection_lost',
  }
}

export const ChatContext = createContext<ChatStream | null>(null)

/** The reply being written, in whichever conversation. It needs `ChatProvider`. */
export function useChat(): ChatStream {
  const chat = use(ChatContext)
  if (!chat) throw new Error('useChat needs ChatProvider')
  return chat
}

/** Sends messages and tracks the reply being streamed. One generation at a time. */
export function useChatStream(): ChatStream {
  const client = useQueryClient()
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [pending, setPending] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [isStreaming, setStreaming] = useState(false)
  const [error, setError] = useState<ChatError | null>(null)
  const controller = useRef<AbortController | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  const send = useCallback<ChatStream['send']>(
    async (id, content, options = {}) => {
      if (controller.current) return false
      const abort = new AbortController()
      controller.current = abort
      setConversationId(id)
      setPending(content)
      setText('')
      setError(null)
      setStreaming(true)

      const append = (message: Message | null) => {
        if (!message) return
        client.setQueryData<Message[]>(messagesKey(id), (current = []) =>
          current.some((m) => m.id === message.id) ? current : [...current, message],
        )
      }
      let accepted = false
      let settled = false
      try {
        await streamReply(
          id,
          content,
          (event) => {
            if (event.type === 'message_started') {
              accepted = true
              append(event.data.user_message)
              setPending(null)
              // The title may have been set from the first question.
              client.setQueryData<Conversation[]>(LIST_KEY, (list) =>
                list?.map((c) => (c.id === id ? event.data.conversation : c)),
              )
            } else if (event.type === 'content_delta') {
              setText((current) => current + event.data.text)
              options.onText?.(event.data.text)
            } else if (event.type === 'action') {
              client.setQueryData<Action[]>(actionsKey(id), (current = []) =>
                current.some((a) => a.id === event.data.id) ? current : [...current, event.data],
              )
              refreshLists(client)
            } else if (event.type === 'approval') {
              client.setQueryData<Approval[]>(approvalsKey(id), (current = []) =>
                current.some((a) => a.id === event.data.id) ? current : [...current, event.data],
              )
            } else if (event.type === 'message_completed') {
              settled = true
              append(event.data.message)
              if (event.data.budget) client.setQueryData(AI_USAGE_KEY, event.data.budget)
              if (!event.data.message) {
                // Nothing was stored: without this the streamed placeholder just vanishes.
                // A reasoning model can spend the whole output limit before writing.
                setError(
                  event.data.truncated
                    ? {
                        message:
                          'The model reached the output limit before writing an answer. Raise the maximum output in Settings, then retry.',
                        canRetry: true,
                        restoreDraft: false,
                        code: 'output_limit',
                      }
                    : {
                        message: 'The model returned an empty answer.',
                        canRetry: true,
                        restoreDraft: false,
                        code: 'empty_reply',
                      },
                )
              }
            } else {
              settled = true
              append(event.data.message_saved)
              if (event.data.budget) client.setQueryData(AI_USAGE_KEY, event.data.budget)
              setError({
                message: event.data.message,
                canRetry: event.data.retryable,
                restoreDraft: false,
                code: event.data.code,
              })
            }
          },
          abort.signal,
          options.spoken,
        )
        if (!settled) setError(describe(new Error('ended early')))
      } catch (failure) {
        if (!abort.signal.aborted) setError(describe(failure))
      } finally {
        controller.current = null
        setStreaming(false)
        setPending(null)
        setText('')
        if (accepted) {
          // The server is the source of truth for what was stored (including a reply
          // interrupted by Stop, which is saved moments after the connection closes).
          const refresh = () => {
            void client.invalidateQueries({ queryKey: messagesKey(id) })
            void client.invalidateQueries({ queryKey: LIST_KEY })
            void client.invalidateQueries({ queryKey: AI_USAGE_KEY })
            // Stored actions and approvals now carry the id of the reply they belong to.
            void client.invalidateQueries({ queryKey: actionsKey(id) })
            void client.invalidateQueries({ queryKey: approvalsKey(id) })
          }
          if (settled) refresh()
          else setTimeout(refresh, 400)
        }
      }
      return accepted
    },
    [client],
  )

  const stop = useCallback(() => controller.current?.abort(), [])

  return { conversationId, pending, text, isStreaming, error, send, stop }
}
