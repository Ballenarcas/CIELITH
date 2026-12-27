import { useState, type FormEvent, type ReactNode } from 'react'

import { ApiError } from '@/api/client'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { EmptyState } from '@/components/ui/EmptyState'
import { AlertTriangle, KeyRound } from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { PageHeader } from '@/components/ui/PageHeader'
import { SectionHeader } from '@/components/ui/SectionHeader'
import { Select } from '@/components/ui/Select'
import { Textarea } from '@/components/ui/Textarea'
import {
  formatEur,
  modelOption,
  unavailableReasonText,
  type AiFx,
  type AiProvider,
  type AiSettings,
  type Budget,
} from '@/features/ai/api'
import { useAiSettings, useAiUsage, useUpdateAiSettings } from '@/features/ai/useAi'
import { NEW_PASSWORD, type UserSettings } from '@/features/auth/api'
import {
  useChangePassword,
  useCurrentUser,
  useSignOutOthers,
  useUpdateUserSettings,
} from '@/features/auth/useAuth'
import type { PushState } from '@/features/notifications/push'
import { canRecord } from '@/features/chat/microphone'
import { usePush, useSwitchPush } from '@/features/notifications/useNotifications'
import { useEdited } from '@/lib/useEdited'
import { cn } from '@/lib/utils'

const ENV_VAR: Record<string, string> = {
  anthropic: 'ANTHROPIC_API_KEY',
  openai: 'OPENAI_API_KEY',
}

function percentLabel(fraction: number): string {
  return `${Number((fraction * 100).toFixed(2))}%`
}

/** Why the rate is an estimate, or null when it is a fresh, dated rate. */
function estimateReason(fx: AiFx): string | null {
  if (!fx.estimated) return null
  const floor = `at least parity plus the ${percentLabel(fx.margin)} margin`
  if (fx.source === 'parity_fallback')
    return `No exchange rate is configured, so costs use ${floor}.`
  if (fx.stale)
    return `The exchange rate is older than ${fx.max_age_days} days, so it is treated as an estimate: costs use ${floor}.`
  return `The exchange rate has no date, so it is treated as an estimate: costs use ${floor}.`
}

const hasVerifiedModel = (provider: AiProvider) =>
  provider.models.some((m) => m.verification.metadata === 'verified')

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) return 'Unable to reach the server. Try again.'
    if (error.status === 422) return 'That value is not allowed. Check the limits and try again.'
    return error.message
  }
  return 'The settings could not be saved. Try again.'
}

export function SettingsPage() {
  const settings = useAiSettings()
  const usage = useAiUsage()
  const { data: auth } = useCurrentUser()

  return (
    <div className="flex flex-col gap-10">
      <PageHeader title="Settings" />

      <div className="grid items-start gap-x-16 gap-y-10 3xl:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-10">
          {settings.isPending ? (
            <Card role="status" className="h-48 animate-pulse bg-surface/60">
              <span className="sr-only">Loading settings…</span>
            </Card>
          ) : settings.isError ? (
            <Card className="p-6">
              <EmptyState
                icon={AlertTriangle}
                title="Settings could not be loaded"
                description="Check your connection and try again."
                action={
                  <Button variant="secondary" size="sm" onClick={() => void settings.refetch()}>
                    Retry
                  </Button>
                }
              />
            </Card>
          ) : (
            <>
              <ProviderSection settings={settings.data} />
              <PersonalitySection settings={settings.data} />
              <BudgetSection
                // Remount when the saved values change so the form shows them.
                key={`${settings.data.monthly_budget_eur}-${settings.data.max_output_tokens}-${settings.data.hard_limit_enabled}`}
                settings={settings.data}
                usage={usage.data}
                usageFailed={usage.isError}
              />
            </>
          )}
          <AccountSection />
        </div>

        <div className="flex min-w-0 flex-col gap-10">
          {settings.data && (
            <EmailSection
              key={`${settings.data.background_model}-${settings.data.writer_model}-${settings.data.background_daily_eur}-${settings.data.auto_draft}`}
              settings={settings.data}
            />
          )}
          {settings.data && <VoiceSection settings={settings.data} />}
          <PushSection />
          {auth && <BriefingSection settings={auth.settings} />}
          {auth && <CalendarSection settings={auth.settings} />}
          {auth && <QuietHoursSection settings={auth.settings} />}
        </div>
      </div>
    </div>
  )
}

/** Title on the left and controls on the right, or stacked on small screens. */
function Section({
  id,
  title,
  description,
  children,
}: {
  id: string
  title: string
  description: string
  children: ReactNode
}) {
  return (
    <section
      aria-labelledby={id}
      className="grid items-start gap-x-12 gap-y-5 border-t border-border pt-8 lg:grid-cols-[15rem_minmax(0,1fr)] 3xl:grid-cols-[12rem_minmax(0,1fr)] 3xl:gap-x-8"
    >
      <SectionHeader id={id} title={title} description={description} />
      <div className="flex min-w-0 flex-col gap-5">{children}</div>
    </section>
  )
}

/** Detail that explains a figure, kept one click away. */
function More({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="text-xs leading-relaxed text-subtle">
      <summary className="w-fit cursor-pointer rounded text-muted hover:text-foreground">
        {label}
      </summary>
      <div className="mt-3 flex flex-col gap-3">{children}</div>
    </details>
  )
}

const PUSH_HELP: Record<Exclude<PushState, 'on' | 'off'>, string> = {
  windows_app:
    'The app shows them while it runs, also after you close its window. Right-click its icon next to the clock to turn them on or off. If none appear, allow them in the settings of Windows.',
  unsupported:
    'This browser cannot receive them. On an iPhone or iPad, add CIELITH to the Home Screen and open it from there.',
  no_key: 'The server cannot send them yet: it needs PUSH_PRIVATE_KEY in its environment.',
  blocked: 'You blocked them for this site. Allow them in the settings of the browser first.',
}

function PushSection() {
  const { data: state, isError } = usePush()
  const update = useSwitchPush()

  return (
    <Section
      id="push-heading"
      title="Notifications on this device"
      description="With CIELITH closed, you are told when a reminder is due, an event is about to start, your briefing is ready, an email needs a reply, a change waits for your approval or something stops working. They never say who wrote or what it says."
    >
      {isError ? (
        <p role="alert" className="text-sm text-danger">
          Unable to check them. Reload the page to try again.
        </p>
      ) : !state ? (
        <p role="status" className="text-sm text-muted">
          Checking this device…
        </p>
      ) : state === 'on' || state === 'off' ? (
        <div className="flex items-center gap-3">
          <Button
            variant={state === 'on' ? 'secondary' : 'primary'}
            disabled={update.isPending}
            onClick={() => update.mutate(state === 'off')}
          >
            {state === 'on' ? 'Turn off' : 'Turn on'}
          </Button>
          {state === 'on' && (
            <span role="status" className="text-xs text-success">
              On
            </span>
          )}
        </div>
      ) : (
        <p className="text-sm text-muted">{PUSH_HELP[state]}</p>
      )}
      {update.isError && (
        <p role="alert" className="text-sm text-danger">
          They could not be changed. Try again.
        </p>
      )}
    </Section>
  )
}

function PersonalitySection({ settings }: { settings: AiSettings }) {
  const update = useUpdateAiSettings()
  const [text, setText] = useEdited(settings.personality)
  const personality = text.trim()
  const dirty = personality !== settings.personality

  const submit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate({ personality })
  }

  return (
    <Section
      id="personality-heading"
      title="Personality"
      description="How the assistant speaks in the chat: its name, what it calls you, its tone and its language. It does not change what it may do or what waits for your approval. It is sent with every message, so a long one costs a little more."
    >
      <form onSubmit={submit} className="flex flex-col gap-5">
        <Textarea
          aria-labelledby="personality-heading"
          className="min-h-40"
          placeholder="Call me by my name. Be brief, with a little irony."
          maxLength={settings.limits.max_personality_length}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        {update.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(update.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={!dirty || update.isPending}>
            {update.isPending ? 'Saving…' : 'Save personality'}
          </Button>
          {update.isSuccess && !dirty && (
            <span role="status" className="text-xs text-success">
              Saved
            </span>
          )}
        </div>
      </form>
    </Section>
  )
}

function VoiceSection({ settings }: { settings: AiSettings }) {
  const update = useUpdateAiSettings()
  const { dictation_enabled: on, dictation_available, dictation_per_minute_usd } = settings
  const talk = settings.talk_model ? `${settings.talk_provider}/${settings.talk_model}` : ''
  const price =
    dictation_per_minute_usd === null ? '' : ` It costs $${dictation_per_minute_usd} a minute.`

  return (
    <Section
      id="voice-heading"
      title="Voice"
      description={`In the chat, dictate a message and read it before sending it, or talk without hands and hear the answer. What you say goes to OpenAI to be turned into text and is not kept.${price} The voice that answers runs on your server and is free.`}
    >
      {!dictation_available && (
        <p className="text-sm text-muted">
          The server cannot do it yet: it needs OPENAI_API_KEY in its environment.
        </p>
      )}
      {(dictation_available || on) && (
        <div className="flex items-center gap-3">
          <Button
            variant={on ? 'secondary' : 'primary'}
            disabled={update.isPending}
            onClick={() => update.mutate({ dictation_enabled: !on })}
          >
            {on ? 'Turn off voice' : 'Turn on voice'}
          </Button>
          {on && (
            <span role="status" className="text-xs text-success">
              On
            </span>
          )}
        </div>
      )}
      {on && !canRecord() && (
        <p className="text-sm text-muted">
          This browser cannot record here. Open CIELITH by its https address.
        </p>
      )}
      {on && (
        <div className="flex flex-col gap-1.5">
          <label htmlFor="talk-model" className="text-sm font-medium text-foreground">
            Model that answers when you talk
          </label>
          <Select
            id="talk-model"
            value={talk}
            disabled={update.isPending}
            onChange={(event) => {
              const [provider, ...model] = event.target.value.split('/')
              update.mutate({
                talk_provider: provider || null,
                talk_model: model.join('/') || null,
              })
            }}
            aria-describedby="talk-model-hint"
            className="sm:max-w-md"
          >
            <option value="">The one of the chat</option>
            {settings.providers.flatMap((provider) =>
              provider.models.map((model) => (
                <option
                  key={`${provider.id}/${model.id}`}
                  value={`${provider.id}/${model.id}`}
                  disabled={!model.available}
                >
                  {provider.label}: {modelOption(model)}
                </option>
              )),
            )}
          </Select>
          <p id="talk-model-hint" className="text-xs leading-relaxed text-subtle">
            A small one answers sooner. When you talk, every model thinks as little as it can.
          </p>
        </div>
      )}
      {on && <PronunciationForm settings={settings} />}
      {update.isError && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(update.error)}
        </p>
      )}
    </Section>
  )
}

function PronunciationForm({ settings }: { settings: AiSettings }) {
  const update = useUpdateAiSettings()
  const [text, setText] = useEdited(settings.pronunciation)
  const pronunciation = text.trim()
  const dirty = pronunciation !== settings.pronunciation

  const submit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate({ pronunciation })
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <div className="flex flex-col gap-1.5">
        <label htmlFor="pronunciation" className="text-sm font-medium text-foreground">
          Pronunciation
        </label>
        <Textarea
          id="pronunciation"
          aria-describedby="pronunciation-help"
          placeholder={'CIELITH = sílith\nArigato = ありがとう'}
          maxLength={settings.limits.max_pronunciation_length}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <p id="pronunciation-help" className="text-xs text-muted">
          One word on each line and how it sounds. What you write in Japanese is said in Japanese.
          The written answer does not change.
        </p>
      </div>
      {update.isError && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(update.error)}
        </p>
      )}
      <div className="flex items-center gap-3">
        <Button type="submit" disabled={!dirty || update.isPending}>
          {update.isPending ? 'Saving…' : 'Save pronunciation'}
        </Button>
        {update.isSuccess && !dirty && (
          <span role="status" className="text-xs text-success">
            Saved
          </span>
        )}
      </div>
    </form>
  )
}

function BriefingSection({ settings }: { settings: UserSettings }) {
  const update = useUpdateUserSettings()
  const [briefing_at, setAt] = useEdited(settings.briefing_at)
  const on = briefing_at !== null
  const dirty = briefing_at !== settings.briefing_at

  const submit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate({ briefing_at })
  }

  return (
    <Section
      id="briefing-heading"
      title="Daily briefing"
      description="A notice each day with how many tasks, reminders and emails wait for you. During quiet hours it waits until the end."
    >
      <form onSubmit={submit} className="flex flex-col gap-5">
        <label className="flex items-center gap-3 text-sm text-foreground">
          <input
            type="checkbox"
            checked={on}
            onChange={(event) =>
              setAt(event.target.checked ? (settings.briefing_at ?? '08:00') : null)
            }
            className="size-4 accent-[var(--color-accent)]"
          />
          Send me a briefing every day
        </label>
        {on && (
          <div className="flex flex-col gap-1.5 sm:max-w-[12rem]">
            <label htmlFor="briefing-at" className="text-sm font-medium text-foreground">
              Time
            </label>
            <Input
              id="briefing-at"
              type="time"
              required
              value={briefing_at}
              onChange={(event) => setAt(event.target.value)}
            />
          </div>
        )}
        {update.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(update.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={!dirty || update.isPending}>
            {update.isPending ? 'Saving…' : 'Save briefing'}
          </Button>
          {update.isSuccess && !dirty && (
            <span role="status" className="text-xs text-success">
              Saved
            </span>
          )}
        </div>
      </form>
    </Section>
  )
}

const NOTICE_MINUTES = [5, 10, 15, 30, 60]

function CalendarSection({ settings }: { settings: UserSettings }) {
  const update = useUpdateUserSettings()

  return (
    <Section
      id="calendar-heading"
      title="Calendar"
      description="A notice before each event starts, except those of the whole day. It needs a calendar, set up on the server. During quiet hours there is none."
    >
      <div className="flex flex-col gap-1.5">
        <label htmlFor="event-notice" className="text-sm font-medium text-foreground">
          Tell me before an event
        </label>
        <Select
          id="event-notice"
          value={settings.event_notice_minutes ?? ''}
          disabled={update.isPending}
          onChange={(event) =>
            update.mutate({ event_notice_minutes: Number(event.target.value) || null })
          }
          className="sm:max-w-md"
        >
          <option value="">Never</option>
          {NOTICE_MINUTES.map((minutes) => (
            <option key={minutes} value={minutes}>
              {minutes} minutes before
            </option>
          ))}
        </Select>
      </div>
      {update.isError && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(update.error)}
        </p>
      )}
    </Section>
  )
}

/** For a lost phone, among others. */
function AccountSection() {
  const change = useChangePassword()
  const signOut = useSignOutOthers()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')

  const submit = (event: FormEvent) => {
    event.preventDefault()
    signOut.reset()
    change.mutate(
      { current, new: next },
      {
        onSuccess: () => {
          setCurrent('')
          setNext('')
        },
      },
    )
  }

  return (
    <Section
      id="account-heading"
      title="Account"
      description="If you lose a device, sign it out from here: it can no longer open CIELITH or get its notices. If someone could know your password, change it too."
    >
      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="secondary"
          disabled={signOut.isPending}
          onClick={() => {
            change.reset()
            signOut.mutate()
          }}
        >
          {signOut.isPending ? 'Signing out…' : 'Sign out my other devices'}
        </Button>
        {signOut.isSuccess && (
          <span role="status" className="text-xs text-success">
            Only this device is signed in
          </span>
        )}
      </div>
      <form onSubmit={submit} className="flex flex-col gap-5">
        <div className="grid gap-5 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="current-password" className="text-sm font-medium text-foreground">
              Current password
            </label>
            <Input
              id="current-password"
              type="password"
              autoComplete="current-password"
              required
              value={current}
              onChange={(event) => setCurrent(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="new-password" className="text-sm font-medium text-foreground">
              New password
            </label>
            <Input
              id="new-password"
              type="password"
              autoComplete="new-password"
              required
              minLength={NEW_PASSWORD.min}
              maxLength={NEW_PASSWORD.max}
              value={next}
              onChange={(event) => setNext(event.target.value)}
              aria-describedby="new-password-hint"
            />
            <p id="new-password-hint" className="text-xs text-subtle">
              At least {NEW_PASSWORD.min} characters. Your other devices will have to sign in again.
            </p>
          </div>
        </div>
        {(change.error ?? signOut.error) && (
          <p role="alert" className="text-sm text-danger">
            {change.error instanceof ApiError && change.error.code === 'wrong_password'
              ? change.error.message
              : errorMessage(change.error ?? signOut.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button
            type="submit"
            disabled={change.isPending || !current || next.length < NEW_PASSWORD.min}
          >
            {change.isPending ? 'Changing…' : 'Change password'}
          </Button>
          {change.isSuccess && !current && !next && (
            <span role="status" className="text-xs text-success">
              Password changed
            </span>
          )}
        </div>
      </form>
    </Section>
  )
}

function QuietHoursSection({ settings }: { settings: UserSettings }) {
  const update = useUpdateUserSettings()
  const [timezone, setTimezone] = useEdited(settings.timezone)
  const [start, setStart] = useEdited(settings.quiet_start)
  const [end, setEnd] = useEdited(settings.quiet_end)
  const quiet = start !== null && end !== null
  const setQuiet = (on: boolean) => {
    setStart(on ? (settings.quiet_start ?? '22:00') : null)
    setEnd(on ? (settings.quiet_end ?? '08:00') : null)
  }
  // The saved zone may be missing from the browser's list (UTC is, in some browsers).
  const zones = [...new Set([settings.timezone, ...Intl.supportedValuesOf('timeZone')])].sort()

  // Both or none: they may come from two different changes.
  const changes = {
    timezone,
    quiet_start: quiet ? start : null,
    quiet_end: quiet ? end : null,
  }
  const dirty =
    timezone !== settings.timezone ||
    changes.quiet_start !== settings.quiet_start ||
    changes.quiet_end !== settings.quiet_end
  const sameTime = quiet && start === end

  const submit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate(changes)
  }

  return (
    <Section
      id="quiet-heading"
      title="Time zone and quiet hours"
      description="During quiet hours, background notices wait until the end. Your reminders still arrive at the time you chose."
    >
      <form onSubmit={submit} className="flex flex-col gap-5">
        <div className="flex flex-col gap-1.5">
          <label htmlFor="timezone" className="text-sm font-medium text-foreground">
            Time zone
          </label>
          <Select
            id="timezone"
            value={timezone}
            onChange={(event) => setTimezone(event.target.value)}
            className="sm:max-w-md"
          >
            {zones.map((zone) => (
              <option key={zone} value={zone}>
                {zone.replaceAll('_', ' ')}
              </option>
            ))}
          </Select>
        </div>

        <label className="flex items-center gap-3 text-sm text-foreground">
          <input
            type="checkbox"
            checked={quiet}
            onChange={(event) => setQuiet(event.target.checked)}
            className="size-4 accent-[var(--color-accent)]"
          />
          Keep quiet hours every day
        </label>

        {quiet && (
          <div className="grid gap-5 sm:max-w-md sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <label htmlFor="quiet-start" className="text-sm font-medium text-foreground">
                From
              </label>
              <Input
                id="quiet-start"
                type="time"
                required
                value={start}
                onChange={(event) => setStart(event.target.value)}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <label htmlFor="quiet-end" className="text-sm font-medium text-foreground">
                Until
              </label>
              <Input
                id="quiet-end"
                type="time"
                required
                value={end}
                onChange={(event) => setEnd(event.target.value)}
                aria-invalid={sameTime}
                aria-describedby={sameTime ? 'quiet-error' : undefined}
              />
            </div>
          </div>
        )}

        {sameTime && (
          <p id="quiet-error" role="alert" className="text-sm text-danger">
            Choose a different end time.
          </p>
        )}
        {update.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(update.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={!dirty || sameTime || update.isPending}>
            {update.isPending ? 'Saving…' : 'Save quiet hours'}
          </Button>
          {update.isSuccess && !dirty && (
            <span role="status" className="text-xs text-success">
              Saved
            </span>
          )}
        </div>
      </form>
    </Section>
  )
}

function ProviderSection({ settings }: { settings: AiSettings }) {
  const update = useUpdateAiSettings()
  const active = settings.providers.find((p) => p.id === settings.provider)
  const current = active?.models.find((m) => m.id === settings.model)

  return (
    <Section
      id="provider-heading"
      title="Provider and model"
      description="One provider is active at a time. If it fails, the assistant says so instead of switching silently."
    >
      {current && !current.available && (
        // The stored choice is kept as it is; nothing is selected in its place.
        <p role="alert" className="text-sm text-danger">
          Your selected model, {current.id}, is not available:{' '}
          {unavailableReasonText(current.unavailable_reason)}. Choose another model.
        </p>
      )}
      <div
        role="radiogroup"
        aria-label="AI provider"
        className="divide-y divide-border overflow-hidden rounded-xl border border-border"
      >
        {settings.providers.map((provider) => {
          const selected = provider.id === settings.provider
          return (
            <button
              key={provider.id}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={!provider.available || update.isPending}
              onClick={() => !selected && update.mutate({ provider: provider.id })}
              className={cn(
                'flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-left transition-colors focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none focus-visible:ring-inset',
                selected ? 'bg-surface' : 'hover:bg-surface',
                !provider.available && 'cursor-not-allowed opacity-70 hover:bg-transparent',
              )}
            >
              <span
                aria-hidden
                className={cn(
                  'grid size-4 shrink-0 place-items-center rounded-full border',
                  selected ? 'border-accent' : 'border-subtle',
                )}
              >
                {selected && <span className="size-2 rounded-full bg-accent" />}
              </span>
              <span className="flex-1 text-sm font-medium text-foreground">{provider.label}</span>
              {!hasVerifiedModel(provider) ? (
                <>
                  <Badge variant="warning" className="w-fit">
                    Not verified
                  </Badge>
                  <span className="basis-full pl-7 text-xs leading-relaxed text-subtle">
                    Implemented, but its models have not been verified against {provider.label}
                    &apos;s documentation, so it cannot be used yet.
                  </span>
                </>
              ) : provider.id === 'mock' ? (
                <Badge className="w-fit">Simulated, no key needed</Badge>
              ) : provider.configured ? (
                <Badge variant="success" className="w-fit">
                  API key configured
                </Badge>
              ) : (
                <>
                  <Badge variant="warning" className="w-fit">
                    <KeyRound className="size-3" aria-hidden />
                    API key missing
                  </Badge>
                  <span className="basis-full pl-7 text-xs leading-relaxed text-subtle">
                    Set <code className="font-mono">{ENV_VAR[provider.id] ?? 'the API key'}</code>{' '}
                    in the server environment and restart the backend.
                  </span>
                </>
              )}
            </button>
          )
        })}
      </div>

      {active && (
        <div className="flex flex-col gap-3">
          <label htmlFor="ai-model" className="text-sm font-medium text-foreground">
            Model
          </label>
          <Select
            id="ai-model"
            value={settings.model}
            disabled={update.isPending}
            onChange={(event) => update.mutate({ model: event.target.value })}
            className="sm:max-w-md"
          >
            {active.models.map((model) => (
              <option key={model.id} value={model.id} disabled={!model.available}>
                {modelOption(model)}
              </option>
            ))}
          </Select>
          {active.id !== 'mock' &&
            current?.verification.metadata === 'verified' &&
            current.warnings.includes('live_access_unverified') && (
              <p className="text-xs leading-relaxed text-subtle">
                Details checked against {active.label}&apos;s documentation
                {current.verification.last_checked_on
                  ? ` on ${current.verification.last_checked_on}`
                  : ''}
                . Access with your API key has not been tested yet.
              </p>
            )}
          <More label="Prices and keys">
            <p>
              Prices come from the pricing catalog on the server (version {settings.pricing_version}
              ). Converted at {settings.usd_to_eur} EUR per USD ({settings.fx.reference}
              {settings.fx.as_of ? `, dated ${settings.fx.as_of}` : ''}), including a{' '}
              {percentLabel(settings.fx.margin)} safety margin. API keys are never shown here and
              never leave the server.
            </p>
          </More>
          {estimateReason(settings.fx) && (
            <p role="note" className="text-xs leading-relaxed text-warning">
              {estimateReason(settings.fx)}
            </p>
          )}
        </div>
      )}
      {update.isError && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(update.error)}
        </p>
      )}
    </Section>
  )
}

function EmailSection({ settings }: { settings: AiSettings }) {
  const update = useUpdateAiSettings()
  const choices = settings.providers.flatMap((provider) =>
    provider.models.map((model) => ({
      key: `${provider.id}/${model.id}`,
      provider,
      model,
    })),
  )
  const saved =
    settings.background_model === null
      ? ''
      : `${settings.background_provider}/${settings.background_model}`
  const [choice, setChoice] = useState(saved)
  const savedWriter =
    settings.writer_model === null ? '' : `${settings.writer_provider}/${settings.writer_model}`
  const [writerChoice, setWriterChoice] = useState(savedWriter)
  const [daily, setDaily] = useState(String(settings.background_daily_eur))
  const [autoDraft, setAutoDraft] = useState(settings.auto_draft)
  const { limits } = settings
  const chosen = choices.find((c) => c.key === choice)
  const writer = choices.find((c) => c.key === writerChoice)
  const dirty =
    choice !== saved ||
    writerChoice !== savedWriter ||
    autoDraft !== settings.auto_draft ||
    Number(daily) !== settings.background_daily_eur

  const submit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate({
      // Only if it changed: a stored model that is no longer available would be refused.
      ...(choice !== saved && {
        background_provider: chosen?.provider.id ?? null,
        background_model: chosen?.model.id ?? null,
      }),
      ...(writerChoice !== savedWriter && {
        writer_provider: writer?.provider.id ?? null,
        writer_model: writer?.model.id ?? null,
      }),
      ...(autoDraft !== settings.auto_draft && { auto_draft: autoDraft }),
      background_daily_eur: Number(daily),
    })
  }

  return (
    <Section
      id="email-heading"
      title="Email"
      description="A model reads each new email, tells you in the bell when one needs a reply and drafts it if you ask. It needs a mailbox, set up on the server."
    >
      <form onSubmit={submit} className="flex flex-col gap-5">
        <div className="flex flex-col gap-1.5">
          <label htmlFor="email-model" className="text-sm font-medium text-foreground">
            Model that reads your email
          </label>
          <Select
            id="email-model"
            value={choice}
            onChange={(event) => setChoice(event.target.value)}
            aria-describedby="email-model-hint"
            className="sm:max-w-md"
          >
            <option value="">None: email is not read by any model</option>
            {choices.map(({ key, provider, model }) => (
              <option key={key} value={key} disabled={!model.available}>
                {provider.label}: {modelOption(model)}
              </option>
            ))}
          </Select>
          <p id="email-model-hint" className="text-xs leading-relaxed text-subtle">
            {chosen
              ? `The sender, the subject and the start of the text of each new email are sent to ${chosen.provider.label}. Bulk mail is not.`
              : 'It sorts and summarizes each email, and writes a draft when you ask. A cheap model is enough to sort.'}
          </p>
          {chosen && !chosen.model.available && (
            <p role="alert" className="text-sm text-danger">
              {chosen.model.id} is not available:{' '}
              {unavailableReasonText(chosen.model.unavailable_reason)}. Choose another model.
            </p>
          )}
        </div>
        {chosen && (
          <div className="flex flex-col gap-1.5">
            <label htmlFor="writer-model" className="text-sm font-medium text-foreground">
              Model that writes your drafts
            </label>
            <Select
              id="writer-model"
              value={writerChoice}
              onChange={(event) => setWriterChoice(event.target.value)}
              aria-describedby="writer-model-hint"
              className="sm:max-w-md"
            >
              <option value="">The same model</option>
              {choices.map(({ key, provider, model }) => (
                <option key={key} value={key} disabled={!model.available}>
                  {provider.label}: {modelOption(model)}
                </option>
              ))}
            </Select>
            <p id="writer-model-hint" className="text-xs leading-relaxed text-subtle">
              {`If you ask for a draft, the text of that email, your name and your instructions are sent to ${(writer ?? chosen).provider.label}.`}
              {writer &&
                writer.key !== chosen.key &&
                ' It also reads the emails that the first model cannot sort, within the daily limit.'}
            </p>
            {writer && !writer.model.available && (
              <p role="alert" className="text-sm text-danger">
                {writer.model.id} is not available:{' '}
                {unavailableReasonText(writer.model.unavailable_reason)}. Choose another model.
              </p>
            )}
          </div>
        )}
        {chosen && (
          <label className="flex items-start gap-3 text-sm text-foreground">
            <input
              type="checkbox"
              checked={autoDraft}
              onChange={(event) => setAutoDraft(event.target.checked)}
              className="mt-0.5 size-4 accent-[var(--color-accent)]"
            />
            <span>
              Write a draft for each email that needs a reply, before I ask
              <span className="mt-0.5 block text-xs leading-relaxed text-subtle">
                The text of the email and your name are sent to {(writer ?? chosen).provider.label}.
                Nothing is sent to anyone else until you approve it. These drafts can use up to half
                of the daily limit.
              </span>
            </span>
          </label>
        )}
        <div className="flex flex-col gap-1.5">
          <label htmlFor="email-daily" className="text-sm font-medium text-foreground">
            Daily limit (EUR)
          </label>
          <Input
            id="email-daily"
            type="number"
            inputMode="decimal"
            min={limits.min_background_daily_eur}
            max={limits.max_background_daily_eur}
            step="0.01"
            required
            value={daily}
            onChange={(event) => setDaily(event.target.value)}
            aria-describedby="email-daily-hint"
            className="sm:max-w-40"
          />
          <p id="email-daily-hint" className="text-xs leading-relaxed text-subtle">
            For sorting, and for the drafts you did not ask for. It always applies, and what is
            spent also counts towards the monthly budget. At the limit, email waits until the next
            day. Drafts you ask for only count towards the monthly budget.
          </p>
        </div>

        {update.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(update.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={!dirty || update.isPending}>
            {update.isPending ? 'Saving…' : 'Save email settings'}
          </Button>
        </div>
      </form>
    </Section>
  )
}

function BudgetSection({
  settings,
  usage,
  usageFailed,
}: {
  settings: AiSettings
  usage: Budget | undefined
  usageFailed: boolean
}) {
  const { data: auth } = useCurrentUser()
  const locale = auth?.settings.locale
  const update = useUpdateAiSettings()
  const [budget, setBudget] = useState(String(settings.monthly_budget_eur))
  const [tokens, setTokens] = useState(String(settings.max_output_tokens))
  const [capped, setCapped] = useState(settings.hard_limit_enabled)
  const { limits } = settings

  const dirty =
    Number(budget) !== settings.monthly_budget_eur ||
    Number(tokens) !== settings.max_output_tokens ||
    capped !== settings.hard_limit_enabled

  const submit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate({
      monthly_budget_eur: Number(budget),
      max_output_tokens: Number(tokens),
      hard_limit_enabled: capped,
    })
  }

  return (
    <Section
      id="budget-heading"
      title="Budget and limits"
      description="Spending is estimated from the tokens each request used."
    >
      <div className="flex flex-col gap-3">
        {usage ? (
          <UsageSummary usage={usage} locale={locale} />
        ) : (
          <p role={usageFailed ? 'alert' : 'status'} className="text-sm text-subtle">
            {usageFailed ? 'Usage could not be loaded.' : 'Loading usage…'}
          </p>
        )}
      </div>

      <form onSubmit={submit} className="flex flex-col gap-5">
        <div className="grid gap-5 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="ai-budget" className="text-sm font-medium text-foreground">
              Monthly budget (EUR)
            </label>
            <Input
              id="ai-budget"
              type="number"
              inputMode="decimal"
              min={limits.min_budget_eur}
              max={limits.max_budget_eur}
              step="0.5"
              required
              value={budget}
              onChange={(event) => setBudget(event.target.value)}
              aria-describedby="ai-budget-hint"
            />
            <p id="ai-budget-hint" className="text-xs text-subtle">
              €5–15 is a sensible range for personal use.
            </p>
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="ai-tokens" className="text-sm font-medium text-foreground">
              Maximum output tokens per reply
            </label>
            <Input
              id="ai-tokens"
              type="number"
              inputMode="numeric"
              min={limits.min_output_tokens}
              max={limits.max_output_tokens}
              step="1"
              required
              value={tokens}
              onChange={(event) => setTokens(event.target.value)}
              aria-describedby="ai-tokens-hint"
            />
            <p id="ai-tokens-hint" className="text-xs text-subtle">
              Longer replies cost more; a reply that hits the limit is cut off.
            </p>
          </div>
        </div>

        <label className="flex items-start gap-3 text-sm text-foreground">
          <input
            type="checkbox"
            checked={capped}
            onChange={(event) => setCapped(event.target.checked)}
            className="mt-0.5 size-4 accent-[var(--color-accent)]"
          />
          <span>
            Block new requests when the monthly budget is reached
            <span className="mt-0.5 block text-xs leading-relaxed text-subtle">
              {capped
                ? 'Requests that could take you over budget are refused with an explanation.'
                : 'Off: the assistant keeps working past the budget. Spending is still shown.'}
            </span>
          </span>
        </label>

        {update.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(update.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={!dirty || update.isPending}>
            {update.isPending ? 'Saving…' : 'Save changes'}
          </Button>
          {update.isSuccess && !dirty && (
            <span role="status" className="text-xs text-success">
              Saved
            </span>
          )}
        </div>
      </form>

      <p className="max-w-3xl text-xs leading-relaxed text-subtle">
        These figures are CIELITH's own estimate, not your provider's invoice. Provider billing can
        lag or differ, and usage made outside CIELITH is not counted, so the limit here is not a
        guaranteed cap. Set a spending limit in the provider's console as well.
      </p>
    </Section>
  )
}

function UsageSummary({ usage, locale }: { usage: Budget; locale: string | undefined }) {
  const percent = Math.min(usage.percent, 100)
  const tone = usage.percent >= 100 ? 'bg-danger' : usage.percent >= 80 ? 'bg-warning' : 'bg-accent'

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-xs text-subtle">Estimated spend, {usage.month}</p>
          <p className="text-2xl font-semibold tracking-tight text-foreground tabular-nums">
            {formatEur(usage.spent_eur, locale)}
            <span className="text-sm font-normal text-muted">
              {' '}
              of {formatEur(usage.budget_eur, locale)}
            </span>
          </p>
        </div>
        <p className="text-sm text-muted tabular-nums">
          {formatEur(usage.remaining_eur, locale)} estimated remaining · {usage.percent.toFixed(1)}%
          used
        </p>
      </div>

      <div className="relative">
        <div
          role="progressbar"
          aria-label="Monthly AI budget used"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(percent)}
          className="h-2 overflow-hidden rounded-full bg-elevated"
        >
          <div
            className={cn('h-full rounded-full transition-[width] duration-300', tone)}
            style={{ width: `${percent}%` }}
          />
        </div>
        {usage.thresholds
          .filter((t) => t < 100)
          .map((threshold) => (
            <span
              key={threshold}
              aria-hidden
              title={`${threshold}% warning`}
              className="absolute top-0 h-2 w-px bg-background/80"
              style={{ left: `${threshold}%` }}
            />
          ))}
      </div>

      {usage.blocked ? (
        <p role="alert" className="text-sm text-danger">
          The monthly budget is reached, so new requests are blocked. Raise the budget or turn off
          the limit below to continue.
        </p>
      ) : usage.reached.length > 0 ? (
        <p role="status" className="text-sm text-warning">
          Warning: {usage.reached.at(-1)}% of the monthly budget has been used.
        </p>
      ) : (
        <p className="text-xs text-subtle">
          Warnings at {usage.thresholds.map((t) => `${t}%`).join(', ')} of the budget.
        </p>
      )}

      {usage.fx_estimated && (
        <p className="text-xs text-subtle">
          Amounts use an estimated exchange rate, so they may be higher than the invoice.
        </p>
      )}

      {usage.estimated_eur > 0 && (
        <p className="text-xs text-subtle">
          {formatEur(usage.estimated_eur, locale)} of this is based on estimated token counts
          (replies that were interrupted before the provider reported usage).
        </p>
      )}

      {usage.by_model.length > 0 && (
        <More label="Usage by model">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[28rem] text-left">
              <caption className="sr-only">Usage by model this month</caption>
              <thead className="text-xs text-subtle">
                <tr>
                  <th scope="col" className="py-1.5 pr-3 font-medium">
                    Model
                  </th>
                  <th scope="col" className="py-1.5 pr-3 text-right font-medium">
                    Requests
                  </th>
                  <th scope="col" className="py-1.5 pr-3 text-right font-medium">
                    Input tokens
                  </th>
                  <th scope="col" className="py-1.5 pr-3 text-right font-medium">
                    Output tokens
                  </th>
                  <th scope="col" className="py-1.5 text-right font-medium">
                    Estimated cost
                  </th>
                </tr>
              </thead>
              <tbody className="text-muted tabular-nums">
                {usage.by_model.map((row) => (
                  <tr key={`${row.provider}/${row.model}`} className="border-t border-border/60">
                    <th scope="row" className="py-1.5 pr-3 font-normal text-foreground">
                      {row.model}
                    </th>
                    <td className="py-1.5 pr-3 text-right">{row.requests}</td>
                    <td className="py-1.5 pr-3 text-right">
                      {row.input_tokens.toLocaleString(locale)}
                    </td>
                    <td className="py-1.5 pr-3 text-right">
                      {row.output_tokens.toLocaleString(locale)}
                    </td>
                    <td className="py-1.5 text-right">{formatEur(row.cost_eur, locale)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </More>
      )}
    </>
  )
}
