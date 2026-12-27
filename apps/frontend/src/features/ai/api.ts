import { z } from 'zod'

import { apiFetch, apiStream } from '@/api/client'

// Prices and capabilities are null (never 0) for a model whose metadata is not verified.
const modelSchema = z.object({
  id: z.string(),
  label: z.string(),
  available: z.boolean(),
  unavailable_reason: z.enum(['metadata_unverified', 'provider_not_configured']).nullable(),
  warnings: z.array(z.literal('live_access_unverified')),
  verification: z.object({
    // Documentary verification against the provider's official documentation.
    metadata: z.enum(['verified', 'unverified']),
    // A real call with the owner's key; never implied by `metadata`.
    live_access: z.enum(['verified', 'unverified']),
    last_checked_on: z.string().nullable(),
  }),
  input_per_mtok_usd: z.number().nullable(),
  output_per_mtok_usd: z.number().nullable(),
  context_window_tokens: z.number().int().nullable(),
  max_output_tokens: z.number().int().nullable(),
  reasoning_efforts: z.array(z.string()).nullable(),
  default_reasoning_effort: z.string().nullable(),
})
export type AiModel = z.infer<typeof modelSchema>

const providerSchema = z.object({
  id: z.string(),
  label: z.string(),
  configured: z.boolean(),
  // An API key AND at least one verified model.
  available: z.boolean(),
  default_model: z.string().nullable(),
  models: z.array(modelSchema),
})
export type AiProvider = z.infer<typeof providerSchema>

// Explains the effective USD->EUR rate (`usd_to_eur`); the rate itself is published once.
const fxSchema = z.object({
  source: z.enum(['environment', 'catalog', 'parity_fallback']),
  reference: z.string(),
  as_of: z.string().nullable(),
  estimated: z.boolean(),
  stale: z.boolean(),
  margin: z.number(),
  max_age_days: z.number().int(),
})
export type AiFx = z.infer<typeof fxSchema>

const settingsSchema = z.object({
  provider: z.string(),
  model: z.string(),
  // Of the chat; null is the model's own default.
  reasoning_effort: z.string().nullable(),
  max_output_tokens: z.number().int(),
  monthly_budget_eur: z.number(),
  hard_limit_enabled: z.boolean(),
  // The model that works without the owner present; both null when it is off.
  background_provider: z.string().nullable(),
  background_model: z.string().nullable(),
  // Writes the drafts and looks again at unsure email; both null: the same model.
  writer_provider: z.string().nullable(),
  writer_model: z.string().nullable(),
  // It also writes a draft before the owner asks, within the daily limit.
  auto_draft: z.boolean(),
  // Answers when the owner talks; both null: the model of the chat.
  talk_provider: z.string().nullable(),
  talk_model: z.string().nullable(),
  background_daily_eur: z.number(),
  dictation_enabled: z.boolean(),
  // The server has the key it needs.
  dictation_available: z.boolean(),
  dictation_per_minute_usd: z.number().nullable(),
  personality: z.string(),
  pronunciation: z.string(),
  warning_thresholds: z.array(z.number()),
  request_timeout_seconds: z.number(),
  providers: z.array(providerSchema),
  pricing_version: z.string(),
  usd_to_eur: z.number(),
  fx: fxSchema,
  limits: z.object({
    min_budget_eur: z.number(),
    max_budget_eur: z.number(),
    min_output_tokens: z.number(),
    max_output_tokens: z.number(),
    min_background_daily_eur: z.number(),
    max_background_daily_eur: z.number(),
    max_dictation_seconds: z.number().int(),
    max_personality_length: z.number().int(),
    max_pronunciation_length: z.number().int(),
  }),
})
export type AiSettings = z.infer<typeof settingsSchema>

export const budgetSchema = z.object({
  month: z.string(),
  currency: z.literal('EUR'),
  budget_eur: z.number(),
  spent_eur: z.number(),
  estimated_eur: z.number(),
  remaining_eur: z.number(),
  percent: z.number(),
  hard_limit_enabled: z.boolean(),
  blocked: z.boolean(),
  thresholds: z.array(z.number()),
  reached: z.array(z.number()),
  requests: z.number().int(),
  input_tokens: z.number().int(),
  output_tokens: z.number().int(),
  by_model: z.array(
    z.object({
      provider: z.string(),
      model: z.string(),
      requests: z.number().int(),
      input_tokens: z.number().int(),
      output_tokens: z.number().int(),
      cost_eur: z.number(),
    }),
  ),
  // The current rate (used for new costs and the cap check) is an estimate.
  fx_estimated: z.boolean(),
})
export type Budget = z.infer<typeof budgetSchema>

export interface AiSettingsChanges {
  provider?: string
  model?: string
  /** One the model offers; null returns to its default. */
  reasoning_effort?: string | null
  monthly_budget_eur?: number
  hard_limit_enabled?: boolean
  max_output_tokens?: number
  /** Sent together; both null turn it off. */
  background_provider?: string | null
  background_model?: string | null
  /** Sent together; both null mean the background model. */
  writer_provider?: string | null
  writer_model?: string | null
  auto_draft?: boolean
  /** Sent together; both null mean the model of the chat. */
  talk_provider?: string | null
  talk_model?: string | null
  background_daily_eur?: number
  dictation_enabled?: boolean
  /** Empty removes it. */
  personality?: string
  /** One word a line, `word = how it sounds`. Empty removes it. */
  pronunciation?: string
}

/** What it costs, or why that is not known. Never an unverified model's prices. */
export function modelPrices(model: AiModel): string | undefined {
  if (model.verification.metadata !== 'verified') return 'unverified'
  if (model.unavailable_reason === 'provider_not_configured') return 'API key missing'
  if (model.input_per_mtok_usd === null || model.output_per_mtok_usd === null) return undefined
  return `$${model.input_per_mtok_usd} / $${model.output_per_mtok_usd}`
}

/** An option label that never shows an unverified model's prices or capabilities. */
export function modelOption(model: AiModel): string {
  if (model.verification.metadata !== 'verified') return `${model.label} — unverified`
  const prices =
    model.input_per_mtok_usd !== null && model.output_per_mtok_usd !== null
      ? ` · $${model.input_per_mtok_usd} in / $${model.output_per_mtok_usd} out per 1M tokens`
      : ''
  const key = model.unavailable_reason === 'provider_not_configured' ? ' — API key missing' : ''
  return `${model.label}${prices}${key}`
}

/** Why a model cannot be used, as a sentence fragment ("…is not available: <this>"). */
export function unavailableReasonText(reason: AiModel['unavailable_reason']): string {
  return reason === 'provider_not_configured'
    ? 'its provider has no API key on the server'
    : 'its details have not been verified'
}

export async function fetchAiSettings(): Promise<AiSettings> {
  return settingsSchema.parse(await apiFetch<unknown>('/ai/settings'))
}

export async function updateAiSettings(changes: AiSettingsChanges): Promise<AiSettings> {
  return settingsSchema.parse(
    await apiFetch<unknown>('/ai/settings', { method: 'PATCH', body: JSON.stringify(changes) }),
  )
}

const transcriptionSchema = z.object({
  /** Empty if nobody spoke. */
  text: z.string(),
  /** Its code, such as "es"; empty if unknown. */
  language: z.string(),
})

/** What a recording says. `samples`: one channel at 16 kHz. */
export async function transcribe(samples: Int16Array<ArrayBuffer>) {
  const answer = await apiFetch<unknown>('/ai/transcriptions', {
    method: 'POST',
    body: samples,
    headers: { 'Content-Type': 'application/octet-stream' },
  })
  return transcriptionSchema.parse(answer)
}

/** A sentence as sound, made by the server. */
export async function speech(text: string, language: string, signal: AbortSignal) {
  const body = JSON.stringify({ text, language })
  const answer = await apiStream('/ai/speech', {
    method: 'POST',
    body,
    signal,
    headers: { Accept: 'audio/wav' },
  })
  return answer.arrayBuffer()
}

export async function fetchUsage(): Promise<Budget> {
  return budgetSchema.parse(await apiFetch<unknown>('/ai/usage'))
}

export function formatEur(value: number, locale?: string): string {
  const options: Intl.NumberFormatOptions = {
    style: 'currency',
    currency: 'EUR',
    // Small amounts need more than two decimals to be meaningful.
    maximumFractionDigits: value !== 0 && Math.abs(value) < 1 ? 4 : 2,
  }
  try {
    return new Intl.NumberFormat(locale, options).format(value)
  } catch {
    return new Intl.NumberFormat(undefined, options).format(value)
  }
}
