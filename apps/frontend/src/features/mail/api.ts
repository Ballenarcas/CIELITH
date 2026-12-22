import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { isoDateTime, pageOf, withQuery } from '@/api/query'

const statusSchema = z.object({
  // Whether an inbox has ever been read for this account.
  set_up: z.boolean(),
  checked_at: isoDateTime.nullable(),
  last_error: z.enum(['auth', 'connection']).nullable(),
})
export type MailStatus = z.infer<typeof statusSchema>

// All the text here was written by a stranger, the summary included: show it only as text.
const emailSchema = z.object({
  id: z.string(),
  received_at: isoDateTime,
  from_name: z.string(),
  from_address: z.string(),
  subject: z.string(),
  bulk: z.boolean(),
  // Null until a model has read it, and always for bulk mail.
  category: z.enum(['reply', 'info', 'noise', 'unsure']).nullable(),
  urgent: z.boolean(),
  summary: z.string().nullable(),
})
export type Email = z.infer<typeof emailSchema>

// The same limits as the server.
export const DRAFT_MAX = 20_000
export const INSTRUCTIONS_MAX = 2_000

const draftSchema = z.object({ text: z.string(), updated_at: isoDateTime })
export type Draft = z.infer<typeof draftSchema>

const replyPreviewSchema = z.object({
  sender: z.string(),
  recipient: z.string(),
  subject: z.string(),
  text: z.string(),
  // Approves exactly the above and nothing else.
  args_hash: z.string(),
})
export type ReplyPreview = z.infer<typeof replyPreviewSchema>

const replySchema = z.object({
  id: z.string(),
  recipient: z.string(),
  subject: z.string(),
  // Null once it has been erased.
  text: z.string().nullable(),
  // `review`: nobody knows whether it was sent.
  status: z.enum(['approved', 'sending', 'sent', 'failed', 'review']),
  error: z.enum(['auth', 'connection', 'rejected', 'expired']).nullable(),
  created_at: isoDateTime,
  updated_at: isoDateTime,
})
export type Reply = z.infer<typeof replySchema>

export const isLeaving = (reply: Reply | undefined) =>
  reply?.status === 'approved' || reply?.status === 'sending'

const emailDetailSchema = emailSchema.extend({
  reply_to: z.string().nullable(),
  // Null once it has been erased.
  text: z.string().nullable(),
  truncated: z.boolean(),
  attachments: z.array(z.string()),
  draft: draftSchema.nullable(),
  can_send: z.boolean(),
  // Those the owner approved, newest first.
  replies: z.array(replySchema),
})
export type EmailDetail = z.infer<typeof emailDetailSchema>

const emailPage = pageOf(emailSchema)

export interface EmailListParams {
  category?: 'reply'
  /** As text because `withQuery` leaves out a false. */
  bulk?: 'false'
  q?: string
}

export async function fetchMailStatus(): Promise<MailStatus> {
  return statusSchema.parse(await apiFetch<unknown>('/mail/status'))
}

export async function fetchEmails(params: EmailListParams, offset: number) {
  return emailPage.parse(await apiFetch<unknown>(withQuery('/mail/emails', { ...params, offset })))
}

const emailPath = (id: string) => `/mail/emails/${encodeURIComponent(id)}`

export async function fetchEmail(id: string): Promise<EmailDetail> {
  return emailDetailSchema.parse(await apiFetch<unknown>(emailPath(id)))
}

/** A model writes it; it takes the place of the current one. */
export async function askForDraft(id: string, instructions: string): Promise<Draft> {
  const init = { method: 'POST', body: JSON.stringify({ instructions }) }
  return draftSchema.parse(await apiFetch<unknown>(`${emailPath(id)}/draft`, init))
}

export async function saveDraft(id: string, text: string): Promise<Draft> {
  const init = { method: 'PUT', body: JSON.stringify({ text }) }
  return draftSchema.parse(await apiFetch<unknown>(`${emailPath(id)}/draft`, init))
}

export async function deleteDraft(id: string): Promise<null> {
  await apiFetch<void>(`${emailPath(id)}/draft`, { method: 'DELETE' })
  return null
}

export async function previewReply(id: string): Promise<ReplyPreview> {
  return replyPreviewSchema.parse(await apiFetch<unknown>(`${emailPath(id)}/reply`))
}

/** The owner approves what `previewReply` showed them. It is sent in the background. */
export async function approveReply(id: string, argsHash: string): Promise<Reply> {
  const init = { method: 'POST', body: JSON.stringify({ args_hash: argsHash }) }
  return replySchema.parse(await apiFetch<unknown>(`${emailPath(id)}/reply`, init))
}
