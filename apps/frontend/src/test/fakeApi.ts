import { vi } from 'vitest'

import type { AiModel, AiSettings, Budget } from '@/features/ai/api'
import type { Activity } from '@/features/activity/api'
import type { Action, Approval, Conversation, Message } from '@/features/chat/api'
import type { EmailDetail, MailStatus, Reply } from '@/features/mail/api'
import type { Memory } from '@/features/memory/api'
import type { Notification } from '@/features/notifications/api'
import type { Reminder } from '@/features/reminders/api'
import type { Task } from '@/features/tasks/api'

export const AUTH = {
  user: { id: 'u1', email: 'ada@example.com', display_name: 'Ada Lovelace' },
  settings: {
    timezone: 'UTC',
    locale: 'en-GB',
    quiet_start: null as string | null,
    quiet_end: null as string | null,
    briefing_at: null as string | null,
    event_notice_minutes: 15 as number | null,
  },
  csrf_token: 'csrf-1',
}

const STAMP = { created_at: '2026-11-01T09:00:00Z', updated_at: '2026-11-02T10:30:00Z' }

export function task(overrides: Partial<Task> = {}): Task {
  return {
    id: crypto.randomUUID(),
    title: 'Write report',
    description: null,
    status: 'todo',
    priority: 'medium',
    due_date: null,
    completed_at: null,
    ...STAMP,
    ...overrides,
  }
}

export function memory(overrides: Partial<Memory> = {}): Memory {
  return {
    id: crypto.randomUUID(),
    content: 'Prefers metric units',
    pinned: true,
    ...STAMP,
    ...overrides,
  }
}

export function notification(overrides: Partial<Notification> = {}): Notification {
  return {
    id: crypto.randomUUID(),
    kind: 'reminder',
    text: 'Stretch',
    link: null,
    created_at: STAMP.created_at,
    read_at: null,
    ...overrides,
  }
}

export interface Call {
  method: string
  url: URL
  path: string
  body: unknown
  csrf: string | undefined
  fileName: string | undefined
}

export function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return { id: crypto.randomUUID(), title: 'New conversation', ...STAMP, ...overrides }
}

export function message(overrides: Partial<Message> & { conversation_id: string }): Message {
  return {
    id: crypto.randomUUID(),
    role: 'user',
    content: 'Hello',
    status: 'completed',
    created_at: STAMP.created_at,
    ...overrides,
  }
}

export function chatAction(overrides: Partial<Action> & { conversation_id: string }): Action {
  return {
    id: crypto.randomUUID(),
    message_id: null,
    entity: 'task',
    entity_id: crypto.randomUUID(),
    operation: 'create',
    label: 'Buy milk',
    fields: [],
    created_at: STAMP.created_at,
    undone_at: null,
    ...overrides,
  }
}

export function chatApproval(overrides: Partial<Approval> & { conversation_id: string }): Approval {
  return {
    id: crypto.randomUUID(),
    message_id: null,
    action_id: null,
    tool: 'delete_task',
    tier: 'L2',
    provenance: 'owner',
    label: 'Buy milk',
    args: { id: crypto.randomUUID() },
    before: null,
    args_hash: 'a'.repeat(64),
    status: 'pending',
    created_at: new Date().toISOString(),
    expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
    decided_at: null,
    ...overrides,
  }
}

export function email(overrides: Partial<EmailDetail> = {}): EmailDetail {
  return {
    id: crypto.randomUUID(),
    received_at: STAMP.created_at,
    from_name: 'Ana',
    from_address: 'ana@example.com',
    subject: 'Lunch',
    bulk: false,
    category: null,
    urgent: false,
    summary: null,
    reply_to: null,
    text: 'Are you free on Friday?',
    truncated: false,
    attachments: [],
    draft: null,
    files: [],
    can_send: false,
    replies: [],
    ...overrides,
  }
}

export function sentReply(overrides: Partial<Reply> = {}): Reply {
  return {
    id: crypto.randomUUID(),
    recipient: 'ana@example.com',
    subject: 'Re: Lunch',
    text: 'Yes!',
    files: [],
    status: 'sent',
    error: null,
    ...STAMP,
    ...overrides,
  }
}

export function activity(overrides: Partial<Activity> & { seq: number }): Activity {
  return {
    actor: 'assistant',
    action: 'create_task',
    outcome: 'executed',
    provenance: 'owner',
    entity: 'task',
    label: 'Buy milk',
    created_at: STAMP.created_at,
    ...overrides,
  }
}

/** A model whose metadata was verified against the provider's documentation. */
export function verifiedModel(
  id: string,
  label: string,
  prices: [number, number],
  overrides: Partial<AiModel> = {},
): AiModel {
  return {
    id,
    label,
    available: true,
    unavailable_reason: null,
    warnings: ['live_access_unverified'],
    verification: {
      metadata: 'verified',
      live_access: 'unverified',
      last_checked_on: '2026-11-12',
    },
    input_per_mtok_usd: prices[0],
    output_per_mtok_usd: prices[1],
    context_window_tokens: 1050000,
    max_output_tokens: 128000,
    reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
    default_reasoning_effort: 'medium',
    ...overrides,
  }
}

/** An unverified model: unavailable, with prices and capabilities published as null. */
export function unverifiedModel(id: string, label: string): AiModel {
  return {
    id,
    label,
    available: false,
    unavailable_reason: 'metadata_unverified',
    warnings: ['live_access_unverified'],
    verification: { metadata: 'unverified', live_access: 'unverified', last_checked_on: null },
    input_per_mtok_usd: null,
    output_per_mtok_usd: null,
    context_window_tokens: null,
    max_output_tokens: null,
    reasoning_efforts: null,
    default_reasoning_effort: null,
  }
}

/** The same settings with one provider's API key removed, as the server reports it. */
export function withoutKey(settings: AiSettings, providerId: string): AiSettings {
  return {
    ...settings,
    providers: settings.providers.map((p) =>
      p.id !== providerId
        ? p
        : {
            ...p,
            configured: false,
            available: false,
            models: p.models.map((m) =>
              m.verification.metadata === 'verified'
                ? { ...m, available: false, unavailable_reason: 'provider_not_configured' }
                : m,
            ),
          },
    ),
  }
}

export function aiSettings(overrides: Partial<AiSettings> = {}): AiSettings {
  return {
    provider: 'openai',
    model: 'gpt-6-luna',
    reasoning_effort: null,
    max_output_tokens: 4096,
    monthly_budget_eur: 10,
    hard_limit_enabled: true,
    background_provider: null,
    background_model: null,
    writer_provider: null,
    writer_model: null,
    auto_draft: false,
    talk_provider: null,
    talk_model: null,
    background_daily_eur: 0.1,
    dictation_enabled: false,
    dictation_available: true,
    dictation_per_minute_usd: 0.0045,
    personality: '',
    pronunciation: '',
    warning_thresholds: [50, 80, 100],
    request_timeout_seconds: 120,
    pricing_version: 'test-1',
    usd_to_eur: 1.05,
    fx: {
      source: 'catalog',
      reference: 'parity fallback: no verified reference rate configured',
      as_of: null,
      estimated: true,
      stale: false,
      margin: 0.05,
      max_age_days: 30,
    },
    limits: {
      min_budget_eur: 1,
      max_budget_eur: 500,
      min_output_tokens: 256,
      max_output_tokens: 32000,
      min_background_daily_eur: 0.01,
      max_background_daily_eur: 5,
      max_dictation_seconds: 120,
      max_personality_length: 4000,
      max_pronunciation_length: 2000,
    },
    // Mirrors the shipped catalog: Anthropic has a key but no verified model.
    providers: [
      {
        id: 'anthropic',
        label: 'Anthropic',
        configured: true,
        available: false,
        default_model: null,
        models: [
          unverifiedModel('claude-opus-5-5', 'Claude Opus 5.5'),
          unverifiedModel('claude-haiku-5-5', 'Claude Haiku 5.5'),
        ],
      },
      {
        id: 'openai',
        label: 'OpenAI',
        configured: true,
        available: true,
        default_model: 'gpt-6-luna',
        models: [
          verifiedModel('gpt-6.1-terra', 'GPT-6.1 Terra', [1, 5]),
          verifiedModel('gpt-6-luna', 'GPT-6 Luna', [0.1, 0.5]),
        ],
      },
    ],
    ...overrides,
  }
}

export function budget(overrides: Partial<Budget> = {}): Budget {
  const base: Budget = {
    month: '2026-11',
    currency: 'EUR',
    budget_eur: 10,
    spent_eur: 0,
    estimated_eur: 0,
    remaining_eur: 10,
    percent: 0,
    hard_limit_enabled: true,
    blocked: false,
    thresholds: [50, 80, 100],
    reached: [],
    requests: 0,
    input_tokens: 0,
    output_tokens: 0,
    by_model: [],
    fx_estimated: true,
  }
  return { ...base, ...overrides }
}

/** Encode events the way the streaming endpoint does. */
export function sse(events: [string, unknown][]): Response {
  const body = events
    .map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`)
    .join('')
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

interface Seed {
  tasks?: Task[]
  memories?: Memory[]
  notifications?: Notification[]
  reminders?: Reminder[]
  conversations?: Conversation[]
  messages?: Message[]
  actions?: Action[]
  /** Newest first, like the server. */
  activity?: Activity[]
  logIntact?: boolean
  approvals?: Approval[]
  /** Newest first, like the server. */
  emails?: EmailDetail[]
  mailStatus?: MailStatus
  /** Changes the next reply asks for, streamed before its text. */
  replyApprovals?: Partial<Approval>[]
  /** Changes the fake assistant makes on every reply (streamed as `action` events). */
  replyActions?: Pick<Action, 'entity' | 'operation' | 'label' | 'fields'>[]
  aiSettings?: AiSettings
  budget?: Budget
  /** Text chunks the fake assistant streams back. */
  reply?: string[]
}

export const json = (data: unknown, status = 200) => Response.json(data, { status })
const notFound = () => json({ error: { code: 'not_found', message: 'Not found.' } }, 404)
export const serverError = () =>
  json({ error: { code: 'internal_error', message: 'Internal server error.' } }, 500)
export const invalid = () =>
  json({ error: { code: 'validation_error', message: 'Invalid request.' } }, 422)
export const modelNotVerified = (provider: string, model: string, label = model) =>
  json(
    {
      error: {
        code: 'model_not_verified',
        message: `${label} (${provider}) is not available: its details have not been verified. Choose another model in Settings.`,
        details: { provider, model },
      },
    },
    422,
  )
const providerNotConfigured = (provider: string) =>
  json(
    {
      error: {
        code: 'provider_not_configured',
        message: `The ${provider} provider has no API key configured on the server.`,
      },
    },
    409,
  )

/**
 * In-memory stand-in for the backend, installed as `fetch`.
 * `overrides` replaces the response of a "METHOD /path" (path without query string).
 */
export function fakeApi(
  seed: Seed = {},
  overrides: Record<string, () => Response | Promise<Response>> = {},
) {
  const db = {
    tasks: [...(seed.tasks ?? [])],
    memories: [...(seed.memories ?? [])],
    notifications: [...(seed.notifications ?? [])],
    reminders: [...(seed.reminders ?? [])],
    conversations: [...(seed.conversations ?? [])],
    messages: [...(seed.messages ?? [])],
    actions: [...(seed.actions ?? [])],
    approvals: [...(seed.approvals ?? [])],
    aiSettings: seed.aiSettings ?? aiSettings(),
    budget: seed.budget ?? budget(),
    settings: AUTH.settings,
    mailStatus: seed.mailStatus ?? {
      set_up: false,
      checked_at: null,
      last_error: null,
      sorting_error: null,
      stopped: false,
      importing: false,
      import_count: null,
      import_capped: false,
    },
  }
  const replyChunks = seed.reply ?? ['Hello', ' **there**']
  const calls: Call[] = []
  // What AI_<PROVIDER>_MODEL names on the fake server (the Anthropic one is unverified).
  const configuredModel: Record<string, string> = {
    openai: 'gpt-6-luna',
    anthropic: 'claude-opus-5-5',
  }
  const selection = (providerId: string, modelId: string) => {
    const provider = db.aiSettings.providers.find((p) => p.id === providerId)
    return { provider, model: provider?.models.find((m) => m.id === modelId) }
  }

  const page = <T>(items: T[], url: URL) => {
    const limit = Number(url.searchParams.get('limit') ?? 50)
    const offset = Number(url.searchParams.get('offset') ?? 0)
    return json({ items: items.slice(offset, offset + limit), total: items.length, limit, offset })
  }
  const has = (text: string, q: string | null) => !q || text.toLowerCase().includes(q.toLowerCase())

  function mail({ url, method, body, fileName }: Call): Response {
    const [id, sub, fileId] = url.pathname.split('/mail/emails/')[1]?.split('/') ?? []
    const emails = seed.emails ?? []
    if (id) {
      const found = emails.find((e) => e.id === id)
      if (!found) return notFound()
      if (sub === 'reply') {
        const text = found.draft?.text ?? ''
        const files = found.files.map(({ name, size }) => ({ name, size }))
        const args_hash = `hash of ${text} ${JSON.stringify(files)}`
        if (method === 'GET') {
          const recipient = found.reply_to ?? found.from_address
          return json({
            sender: 'me@example.com',
            recipient,
            subject: `Re: ${found.subject}`,
            text,
            files,
            args_hash,
          })
        }
        if ((body as { args_hash: string }).args_hash !== args_hash) {
          return json({ error: { code: 'reply_changed', message: 'It changed.' } }, 409)
        }
        found.replies = [sentReply({ text, files, status: 'approved' }), ...found.replies]
        return json(found.replies[0], 202)
      }
      if (sub === 'files') {
        if (method === 'DELETE') {
          found.files = found.files.filter((file) => file.id !== fileId)
          return new Response(null, { status: 204 })
        }
        const name = decodeURIComponent(fileName ?? '')
        const file = { id: crypto.randomUUID(), name, size: (body as File).size }
        found.files = [...found.files, file]
        return json(file, 201)
      }
      if (sub !== 'draft') return json(found)
      if (method === 'DELETE') {
        found.draft = null
        found.files = []
        return new Response(null, { status: 204 })
      }
      const { text, instructions } = body as { text?: string; instructions?: string }
      found.draft = {
        text: text?.trim() ?? `Written: ${instructions}`,
        proposed: false,
        updated_at: STAMP.updated_at,
      }
      return json(found.draft)
    }
    const [q, category, bulk] = ['q', 'category', 'bulk'].map((k) => url.searchParams.get(k))
    return page(
      emails.filter(
        (e) =>
          has(`${e.subject} ${e.from_name} ${e.from_address}`, q ?? null) &&
          (!category || e.category === category) &&
          (!bulk || String(e.bulk) === bulk),
      ),
      url,
    )
  }

  function list(kind: keyof typeof db, url: URL): Response {
    const p = url.searchParams
    const q = p.get('q')
    if (kind === 'tasks') {
      const [status, from, to] = ['status', 'due_from', 'due_to'].map((k) => p.get(k))
      return page(
        db.tasks.filter(
          (x) =>
            has(x.title, q) &&
            (!status || x.status === status) &&
            (p.get('open') !== 'true' || x.status !== 'done') &&
            ((p.get('or_in_progress') === 'true' && x.status === 'in_progress') ||
              ((!from || (x.due_date !== null && x.due_date >= from)) &&
                (!to || (x.due_date !== null && x.due_date <= to)))),
        ),
        url,
      )
    }
    const pinned = p.get('pinned')
    return page(
      db.memories
        .filter((x) => has(x.content, q) && (pinned === null || String(x.pinned) === pinned))
        .sort((a, b) => Number(b.pinned) - Number(a.pinned)),
      url,
    )
  }

  function search(q: string): Response {
    return json({
      items: db.tasks
        .filter((x) => has(x.title, q))
        .map((x) => ({ type: 'task', id: x.id, title: x.title, detail: x.status })),
    })
  }

  function resource(kind: keyof typeof db, call: Call): Response {
    const rows = db[kind] as { id: string }[]
    const id = call.path.split('/')[2]
    const body = (call.body ?? {}) as Record<string, unknown>
    if (id === undefined) {
      if (call.method === 'GET') return list(kind, call.url)
      const created: { id: string } = kind === 'tasks' ? task(body) : memory(body)
      rows.unshift(created)
      return json(created, 201)
    }
    const index = rows.findIndex((row) => row.id === id)
    if (index < 0) return notFound()
    if (call.method === 'DELETE') {
      rows.splice(index, 1)
      return new Response(null, { status: 204 })
    }
    if (call.method === 'PATCH') rows[index] = { ...rows[index]!, ...body }
    const row = rows[index]!
    return json(row)
  }

  function chat(call: Call): Response {
    const [, , id, sub, action] = call.path.split('/')
    if (id === undefined) {
      if (call.method === 'GET') return page(db.conversations, call.url)
      const created = conversation()
      db.conversations.unshift(created)
      return json(created, 201)
    }
    const index = db.conversations.findIndex((c) => c.id === id)
    const found = db.conversations[index]
    if (!found) return notFound()
    if (sub === undefined) {
      if (call.method === 'DELETE') {
        db.conversations.splice(index, 1)
        db.messages = db.messages.filter((m) => m.conversation_id !== id)
        return new Response(null, { status: 204 })
      }
      if (call.method === 'PATCH') {
        db.conversations[index] = { ...found, ...(call.body as Partial<Conversation>) }
      }
      return json(db.conversations[index])
    }
    const thread = db.messages.filter((m) => m.conversation_id === id)
    if (action === undefined) return page([...thread].reverse(), call.url)

    // POST /conversations/{id}/messages/stream — refused like prepare_turn, before anything
    // is stored: an unverified model first, then a provider without a key.
    const selected = selection(db.aiSettings.provider, db.aiSettings.model)
    if (selected.model?.verification.metadata !== 'verified') {
      return modelNotVerified(db.aiSettings.provider, db.aiSettings.model, selected.model?.label)
    }
    if (!selected.provider?.configured) return providerNotConfigured(db.aiSettings.provider)
    const content = (call.body as { content?: string }).content
    const asked = content ? message({ conversation_id: id, content }) : null
    if (asked) {
      db.messages.push(asked)
      if (found.title === 'New conversation') {
        db.conversations[index] = { ...found, title: content!.slice(0, 60) }
      }
    }
    const answer = message({
      conversation_id: id,
      role: 'assistant',
      content: replyChunks.join(''),
    })
    db.messages.push(answer)
    const made = (seed.replyActions ?? []).map((a) => chatAction({ conversation_id: id, ...a }))
    db.actions.push(...made.map((a) => ({ ...a, message_id: answer.id })))
    const asks = (seed.replyApprovals ?? []).map((a) => chatApproval({ conversation_id: id, ...a }))
    db.approvals.push(...asks.map((a) => ({ ...a, message_id: answer.id })))
    return sse([
      [
        'message_started',
        {
          conversation: db.conversations[index],
          user_message: asked,
          provider: db.aiSettings.provider,
          model: db.aiSettings.model,
        },
      ],
      ...made.map((a): [string, unknown] => ['action', a]),
      ...asks.map((a): [string, unknown] => ['approval', a]),
      ...replyChunks.map((text): [string, unknown] => ['content_delta', { text }]),
      ['usage', { cost: 0.01 }],
      ['message_completed', { message: answer, truncated: false, budget: db.budget }],
    ])
  }

  function approvals(call: Call): Response {
    // GET /ai/approvals?conversation_id, POST /ai/approvals/{id}/approve|deny
    const [, , , id, decision] = call.path.split('/')
    if (id === undefined) {
      const wanted = call.url.searchParams.get('conversation_id')
      return page(
        db.approvals.filter((a) => a.conversation_id === wanted),
        call.url,
      )
    }
    const index = db.approvals.findIndex((a) => a.id === id)
    const found = db.approvals[index]
    if (!found) return notFound()
    if (found.status !== 'pending') {
      const message = 'This request was already decided.'
      return json({ error: { code: 'approval_already_decided', message } }, 409)
    }
    let action: Action | null = null
    if (decision === 'approve') {
      if ((call.body as { args_hash?: string }).args_hash !== found.args_hash) {
        return json({ error: { code: 'approval_mismatch', message: 'Not what you saw.' } }, 409)
      }
      action = chatAction({
        conversation_id: found.conversation_id,
        message_id: found.message_id,
        operation: 'delete',
        label: found.label ?? '',
      })
      db.actions.push(action)
    }
    const approval: Approval = {
      ...found,
      status: action ? 'approved' : 'denied',
      action_id: action?.id ?? null,
      decided_at: STAMP.created_at,
    }
    db.approvals[index] = approval
    return json({ approval, action, error: null })
  }

  function actions(call: Call): Response {
    // GET /ai/actions?conversation_id&limit&offset, POST /ai/actions/{id}/undo
    const [, , , id, sub] = call.path.split('/')
    if (id === undefined) {
      const wanted = call.url.searchParams.get('conversation_id')
      if (!wanted || !db.conversations.some((c) => c.id === wanted)) return notFound()
      return page(
        db.actions.filter((a) => a.conversation_id === wanted),
        call.url,
      )
    }
    const index = db.actions.findIndex((a) => a.id === id)
    const found = db.actions[index]
    if (!found || sub !== 'undo') return notFound()
    if (found.undone_at) {
      return json(
        { error: { code: 'action_already_undone', message: 'This change was already undone.' } },
        409,
      )
    }
    db.actions[index] = { ...found, undone_at: STAMP.created_at }
    return json(db.actions[index])
  }

  const fn = vi.fn((input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://test')
    const headers = init?.headers as Record<string, string> | undefined
    const call: Call = {
      method: init?.method ?? 'GET',
      url,
      path: url.pathname.replace('/api/v1', ''),
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body,
      csrf: headers?.['X-CSRF-Token'],
      fileName: headers?.['X-File-Name'],
    }
    calls.push(call)

    const override = overrides[`${call.method} ${call.path}`]
    if (override) return Promise.resolve(override())
    if (call.path === '/auth/me') {
      return Promise.resolve(json({ ...AUTH, settings: db.settings }))
    }
    if (call.path === '/settings') {
      db.settings = { ...db.settings, ...(call.body as Partial<typeof AUTH.settings>) }
      return Promise.resolve(json(db.settings))
    }
    if (call.path === '/notifications/read') {
      const { ids } = call.body as { ids: string[] }
      db.notifications = db.notifications.map((n) =>
        ids.includes(n.id) ? { ...n, read_at: STAMP.updated_at } : n,
      )
      return Promise.resolve(new Response(null, { status: 204 }))
    }
    if (call.path === '/notifications/read-all') {
      const { until } = call.body as { until: string }
      db.notifications = db.notifications.map((n) =>
        n.created_at <= until ? { ...n, read_at: n.read_at ?? STAMP.updated_at } : n,
      )
      return Promise.resolve(new Response(null, { status: 204 }))
    }
    if (call.path.startsWith('/reminders')) {
      const id = call.path.split('/')[2]
      if (call.method === 'POST') {
        const { text, at } = call.body as { text: string; at: string }
        const created = { id: crypto.randomUUID(), text, remind_at: `${at}:00Z` }
        db.reminders.push(created)
        return Promise.resolve(json(created, 201))
      }
      if (call.method === 'DELETE') {
        db.reminders = db.reminders.filter((r) => r.id !== id)
        return Promise.resolve(new Response(null, { status: 204 }))
      }
      return Promise.resolve(page(db.reminders, url))
    }
    if (call.path === '/auth/password' || call.path === '/auth/sign-out-others') {
      return Promise.resolve(new Response(null, { status: 204 }))
    }
    if (call.path === '/notifications') {
      const items = db.notifications
      const unread = items.filter((n) => n.read_at === null).length
      return Promise.resolve(json({ items, total: items.length, unread, limit: 20, offset: 0 }))
    }
    if (call.path === '/briefing') {
      const empty = { items: [], emails: 0, calendar_failed: false, calendar_incomplete: false }
      return Promise.resolve(json(empty))
    }
    if (call.path === '/health') return Promise.resolve(json({ status: 'ok', database: 'up' }))
    if (call.path === '/search') return Promise.resolve(search(url.searchParams.get('q') ?? ''))
    if (call.path === '/ai/activity') return Promise.resolve(page(seed.activity ?? [], url))
    if (call.path === '/mail/status') return Promise.resolve(json(db.mailStatus))
    if (call.path === '/mail/import') {
      db.mailStatus = { ...db.mailStatus, importing: true, import_count: 0, import_capped: false }
      return Promise.resolve(json(db.mailStatus, 202))
    }
    if (call.path.startsWith('/mail/emails')) return Promise.resolve(mail(call))
    if (call.path === '/ai/activity/check') {
      return Promise.resolve(json({ intact: seed.logIntact ?? true }))
    }
    if (call.path.startsWith('/ai/approvals')) return Promise.resolve(approvals(call))
    if (call.path.startsWith('/ai/actions')) return Promise.resolve(actions(call))
    if (call.path === '/ai/transcriptions') {
      return Promise.resolve(json({ text: 'What tasks are due?', language: 'en' }))
    }
    if (call.path === '/ai/speech') return Promise.resolve(new Response('sound'))
    if (call.path === '/ai/usage') return Promise.resolve(json(db.budget))
    if (call.path === '/ai/settings') {
      if (call.method === 'PATCH') {
        const changes = call.body as Partial<AiSettings>
        if (changes.provider !== undefined || changes.model !== undefined) {
          // Same order as the backend: unknown_model, model_not_verified, provider_not_configured.
          const providerId = changes.provider ?? db.aiSettings.provider
          const switching = changes.provider !== undefined && providerId !== db.aiSettings.provider
          const modelId =
            changes.model ?? (switching ? (configuredModel[providerId] ?? '') : db.aiSettings.model)
          const target = selection(providerId, modelId)
          if (!target.model) {
            return Promise.resolve(
              json({ error: { code: 'unknown_model', message: `${modelId} is unknown.` } }, 422),
            )
          }
          if (target.model.verification.metadata !== 'verified') {
            return Promise.resolve(modelNotVerified(providerId, modelId, target.model.label))
          }
          if (!target.provider?.configured) {
            return Promise.resolve(providerNotConfigured(providerId))
          }
          db.aiSettings = { ...db.aiSettings, provider: providerId, model: modelId }
        }
        const { monthly_budget_eur, hard_limit_enabled, max_output_tokens } = changes
        const { background_provider, background_model, background_daily_eur } = changes
        const { writer_provider, writer_model, reasoning_effort, dictation_enabled } = changes
        db.aiSettings = {
          ...db.aiSettings,
          ...(monthly_budget_eur !== undefined && { monthly_budget_eur }),
          ...(hard_limit_enabled !== undefined && { hard_limit_enabled }),
          ...(max_output_tokens !== undefined && { max_output_tokens }),
          ...(reasoning_effort !== undefined && { reasoning_effort }),
          ...(background_provider !== undefined && { background_provider }),
          ...(background_model !== undefined && { background_model }),
          ...(writer_provider !== undefined && { writer_provider }),
          ...(writer_model !== undefined && { writer_model }),
          ...(changes.auto_draft !== undefined && { auto_draft: changes.auto_draft }),
          ...(changes.talk_provider !== undefined && { talk_provider: changes.talk_provider }),
          ...(changes.talk_model !== undefined && { talk_model: changes.talk_model }),
          ...(background_daily_eur !== undefined && { background_daily_eur }),
          ...(dictation_enabled !== undefined && { dictation_enabled }),
          ...(changes.personality !== undefined && { personality: changes.personality }),
          ...(changes.pronunciation !== undefined && { pronunciation: changes.pronunciation }),
        }
        if (changes.monthly_budget_eur !== undefined) {
          db.budget = { ...db.budget, budget_eur: changes.monthly_budget_eur }
        }
      }
      return Promise.resolve(json(db.aiSettings))
    }
    if (call.path.startsWith('/conversations')) return Promise.resolve(chat(call))
    const kind = call.path.split('/')[1]
    if (kind === 'tasks' || kind === 'memories') {
      return Promise.resolve(resource(kind, call))
    }
    return Promise.resolve(notFound())
  })
  vi.stubGlobal('fetch', fn)

  return {
    db,
    calls,
    /** Calls to one resource, e.g. `sent('POST', '/tasks')`; the path matches by prefix. */
    sent: (method: string, prefix: string) =>
      calls.filter((c) => c.method === method && c.path.startsWith(prefix)),
  }
}
