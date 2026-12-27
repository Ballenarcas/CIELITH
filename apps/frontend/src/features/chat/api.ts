import { z } from 'zod'

import { apiFetch, apiStream } from '@/api/client'
import { isoDateTime, pageOf, withQuery } from '@/api/query'
import { budgetSchema } from '@/features/ai/api'

export const MESSAGE_MAX_LENGTH = 16_000

const conversationSchema = z.object({
  id: z.string(),
  title: z.string(),
  created_at: isoDateTime,
  updated_at: isoDateTime,
})
export type Conversation = z.infer<typeof conversationSchema>

const messageSchema = z.object({
  id: z.string(),
  conversation_id: z.string(),
  role: z.enum(['user', 'assistant']),
  content: z.string(),
  status: z.enum(['completed', 'truncated', 'interrupted', 'error']),
  created_at: isoDateTime,
})
export type Message = z.infer<typeof messageSchema>

const conversationPage = pageOf(conversationSchema)
const messagePage = pageOf(messageSchema)

export async function fetchConversations(): Promise<Conversation[]> {
  const page = conversationPage.parse(
    await apiFetch<unknown>(withQuery('/conversations', { limit: 100 })),
  )
  return page.items
}

export async function createConversation(): Promise<Conversation> {
  return conversationSchema.parse(
    await apiFetch<unknown>('/conversations', { method: 'POST', body: '{}' }),
  )
}

export async function renameConversation(id: string, title: string): Promise<Conversation> {
  return conversationSchema.parse(
    await apiFetch<unknown>(`/conversations/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    }),
  )
}

export async function deleteConversation(id: string): Promise<void> {
  await apiFetch<void>(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

/** The latest messages of a conversation, oldest first. */
export async function fetchMessages(conversationId: string): Promise<Message[]> {
  // shortcut: only the newest 100 messages are loaded, add paging for longer threads.
  const page = messagePage.parse(
    await apiFetch<unknown>(
      withQuery(`/conversations/${encodeURIComponent(conversationId)}/messages`, { limit: 100 }),
    ),
  )
  return page.items.reverse()
}

// --- assistant actions -------------------------------------------------------------

const actionSchema = z.object({
  id: z.string(),
  conversation_id: z.string(),
  message_id: z.string().nullable(),
  entity: z.enum(['task', 'memory', 'reminder']),
  entity_id: z.string(),
  operation: z.enum(['create', 'update', 'delete']),
  label: z.string(),
  fields: z.array(z.string()),
  created_at: isoDateTime,
  undone_at: isoDateTime.nullable(),
})
export type Action = z.infer<typeof actionSchema>

const PAGE_SIZE = 100 // the server's page cap

/** Every row of a list that belongs to a conversation, oldest first. */
async function fetchAll<T extends z.ZodType>(
  path: string,
  schema: T,
  conversationId: string,
): Promise<z.infer<T>[]> {
  const pageSchema = pageOf(schema)
  const items: z.infer<T>[] = []
  for (;;) {
    const page = pageSchema.parse(
      await apiFetch<unknown>(
        withQuery(path, {
          conversation_id: conversationId,
          limit: PAGE_SIZE,
          offset: items.length,
        }),
      ),
    )
    items.push(...page.items)
    if (page.items.length === 0 || items.length >= page.total) return items
  }
}

/** Every change the assistant made in a conversation, oldest first. */
export function fetchActions(conversationId: string): Promise<Action[]> {
  return fetchAll('/ai/actions', actionSchema, conversationId)
}

export async function undoAction(id: string): Promise<Action> {
  return actionSchema.parse(
    await apiFetch<unknown>(`/ai/actions/${encodeURIComponent(id)}/undo`, { method: 'POST' }),
  )
}

/** Why a change waits, from the `provenance` of its turn. Empty: only the owner's words. */
export function provenanceText(provenance: string): string {
  const sources = provenance.split('+')
  const read = sources.filter((source) => source !== 'owner' && source !== 'voice')
  return [
    ...(sources.includes('voice') ? ['by voice'] : []),
    ...(read.length ? [`after reading your ${read.join(' and ')}`] : []),
  ].join(', ')
}

// --- approvals ---------------------------------------------------------------------

const approvalSchema = z.object({
  id: z.string(),
  conversation_id: z.string(),
  message_id: z.string().nullable(),
  action_id: z.string().nullable(),
  tool: z.string(),
  tier: z.enum(['L0', 'L1', 'L2']),
  provenance: z.string(),
  label: z.string().nullable(),
  args: z.record(z.string(), z.unknown()),
  // What the item has now in each of those values, while a change of it waits.
  before: z.record(z.string(), z.unknown()).nullable(),
  args_hash: z.string(),
  status: z.enum(['pending', 'approved', 'denied', 'expired', 'failed']),
  created_at: isoDateTime,
  expires_at: isoDateTime,
  decided_at: isoDateTime.nullable(),
})
export type Approval = z.infer<typeof approvalSchema>

const decisionSchema = z.object({
  approval: approvalSchema,
  action: actionSchema.nullable(),
  error: z.string().nullable(),
})

/** Everything the assistant asked to do in a conversation, decided or not, oldest first. */
export function fetchApprovals(conversationId: string): Promise<Approval[]> {
  return fetchAll('/ai/approvals', approvalSchema, conversationId)
}

/** Approving sends back the hash of what was shown, so nothing else can run. */
export async function decideApproval(approval: Approval, decision: 'approve' | 'deny') {
  return decisionSchema.parse(
    await apiFetch<unknown>(`/ai/approvals/${encodeURIComponent(approval.id)}/${decision}`, {
      method: 'POST',
      ...(decision === 'approve' && { body: JSON.stringify({ args_hash: approval.args_hash }) }),
    }),
  )
}

// --- streaming ---------------------------------------------------------------------

const startedSchema = z.object({
  conversation: conversationSchema,
  user_message: messageSchema.nullable(),
  provider: z.string(),
  model: z.string(),
})
const completedSchema = z.object({
  message: messageSchema.nullable(),
  truncated: z.boolean(),
  budget: budgetSchema.nullable(),
})
const errorSchema = z.object({
  code: z.string(),
  message: z.string(),
  retryable: z.boolean(),
  message_saved: messageSchema.nullable(),
  budget: budgetSchema.nullable(),
})

export type StreamEvent =
  | { type: 'message_started'; data: z.infer<typeof startedSchema> }
  | { type: 'content_delta'; data: { text: string } }
  | { type: 'message_completed'; data: z.infer<typeof completedSchema> }
  | { type: 'error'; data: z.infer<typeof errorSchema> }
  | { type: 'action'; data: Action }
  | { type: 'approval'; data: Approval }

function parseEvent(block: string): StreamEvent | null {
  let type = ''
  let data = ''
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) type = line.slice(6).trim()
    else if (line.startsWith('data:')) data += line.slice(5).trim()
  }
  if (!type || !data) return null
  const payload: unknown = JSON.parse(data)
  switch (type) {
    case 'message_started':
      return { type, data: startedSchema.parse(payload) }
    case 'content_delta':
      return { type, data: z.object({ text: z.string() }).parse(payload) }
    case 'message_completed':
      return { type, data: completedSchema.parse(payload) }
    case 'error':
      return { type, data: errorSchema.parse(payload) }
    case 'action':
      return { type, data: actionSchema.parse(payload) }
    case 'approval':
      return { type, data: approvalSchema.parse(payload) }
    default:
      return null // e.g. `usage`: the summary arrives with the final event
  }
}

/**
 * Send a message (or, with `content` null, retry the unanswered one) and report the
 * reply as it is generated. Resolves when the stream ends; rejects with `ApiError`
 * when the server refuses the request, and with an `AbortError` when `signal` aborts.
 */
export async function streamReply(
  conversationId: string,
  content: string | null,
  onEvent: (event: StreamEvent) => void,
  signal: AbortSignal,
  spoken = false,
): Promise<void> {
  const response = await apiStream(
    `/conversations/${encodeURIComponent(conversationId)}/messages/stream`,
    {
      method: 'POST',
      body: JSON.stringify(content === null ? {} : { content, ...(spoken && { spoken }) }),
      signal,
    },
  )
  const reader = response.body?.getReader()
  if (!reader) throw new Error('Streaming is not supported in this browser.')
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const event = parseEvent(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      if (event) onEvent(event)
      boundary = buffer.indexOf('\n\n')
    }
    if (done) return
  }
}
