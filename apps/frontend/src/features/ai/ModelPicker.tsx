import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { Check, ChevronDown, ClaudeLogo, OpenAiLogo, type Icon } from '@/components/ui/icons'
import { cn } from '@/lib/utils'

import { modelPrices, type AiSettings, type AiSettingsChanges } from './api'

const LOGOS: Record<string, Icon> = { anthropic: ClaudeLogo, openai: OpenAiLogo }

const EFFORT_NAMES: Record<string, string> = { xhigh: 'Extra high' }
const effortName = (level: string) =>
  EFFORT_NAMES[level] ?? level.charAt(0).toUpperCase() + level.slice(1)

/**
 * Switches the account's model, and how much it thinks, without leaving the chat.
 * The list opens above the nearest positioned box: the one of the composer.
 */
export function ModelPicker({
  settings,
  disabled,
  onChange,
}: {
  settings: AiSettings | undefined
  disabled: boolean
  onChange: (changes: AiSettingsChanges) => void
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    root.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus()
    const closeOutside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [open])

  const choices = (settings?.providers ?? []).flatMap((provider) =>
    provider.models
      .map((model) => ({
        provider,
        model,
        chosen: provider.id === settings?.provider && model.id === settings.model,
      }))
      // An unusable stored selection stays listed, so the control never shows another model.
      .filter(({ model, chosen }) => model.available || chosen),
  )

  if (!settings || !choices.some(({ model }) => model.available)) {
    return (
      <Link
        to="/settings"
        className="rounded text-xs text-subtle transition-colors hover:text-accent focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
      >
        AI settings
      </Link>
    )
  }

  const current = choices.find(({ chosen }) => chosen)
  const efforts = current?.model.available ? (current.model.reasoning_efforts ?? []) : []
  const usual = current?.model.default_reasoning_effort ?? null
  const effort = efforts.find((level) => level === settings.reasoning_effort) ?? usual
  const name = current?.model.label ?? settings.model
  const CurrentLogo = LOGOS[settings.provider]

  return (
    <div
      ref={root}
      className="min-w-0"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !open) return
        setOpen(false)
        trigger.current?.focus()
      }}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget))
          setOpen(false)
      }}
    >
      <button
        ref={trigger}
        type="button"
        aria-label={`Model: ${name}${efforts.length > 0 ? `. Effort: ${effort ? effortName(effort) : 'Default'}` : ''}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        title="Changes the model for every conversation, from the next message"
        onClick={() => setOpen(!open)}
        className="flex h-9 max-w-full items-center gap-2 rounded-lg px-2.5 text-sm text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none aria-expanded:bg-elevated aria-expanded:text-foreground"
      >
        {CurrentLogo && <CurrentLogo className="size-4 shrink-0" aria-hidden />}
        <span className="truncate">{name}</span>
        {efforts.length > 0 && effort && (
          <span className="shrink-0 text-subtle">{effortName(effort)}</span>
        )}
        <ChevronDown className="size-3.5 shrink-0" aria-hidden />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Model and effort"
          className="absolute inset-x-0 bottom-full z-20 mb-2 flex max-h-[min(32rem,65dvh)] flex-col overflow-y-auto rounded-xl border border-border bg-surface shadow-2xl sm:left-auto sm:w-[34rem] sm:flex-row"
        >
          <Column title="Model" note="USD per 1M tokens, in / out" className="flex-1">
            {choices.map(({ provider, model, chosen }) => {
              const Logo = LOGOS[provider.id]
              return (
                <Choice
                  key={`${provider.id}/${model.id}`}
                  chosen={chosen}
                  disabled={disabled || !model.available}
                  onChoose={() => onChange({ provider: provider.id, model: model.id })}
                  note={modelPrices(model)}
                >
                  {Logo && <Logo className="size-4 shrink-0 text-muted" aria-hidden />}
                  <span className="truncate">{model.label}</span>
                </Choice>
              )
            })}
          </Column>
          {efforts.length > 0 && (
            <Column
              title="Effort"
              note="More is slower and costs more"
              className="border-t border-border sm:w-52 sm:border-t-0 sm:border-l"
            >
              {usual === null && (
                <Choice
                  chosen={effort === null}
                  disabled={disabled}
                  onChoose={() => onChange({ reasoning_effort: null })}
                >
                  Default
                </Choice>
              )}
              {efforts.map((level) => (
                <Choice
                  key={level}
                  chosen={level === effort}
                  disabled={disabled}
                  // The usual one is stored as "no choice", so it follows the model.
                  onChoose={() => onChange({ reasoning_effort: level === usual ? null : level })}
                  note={level === usual ? 'Default' : undefined}
                >
                  {effortName(level)}
                </Choice>
              ))}
            </Column>
          )}
        </div>
      )}
    </div>
  )
}

function Column({
  title,
  note,
  className,
  children,
}: {
  title: string
  note: string
  className?: string
  children: ReactNode
}) {
  return (
    <div role="group" aria-label={title} className={cn('min-w-0 p-2', className)}>
      <div className="px-2 pt-1 pb-2">
        <p className="text-sm font-medium text-foreground">{title}</p>
        <p className="text-xs text-subtle">{note}</p>
      </div>
      {children}
    </div>
  )
}

function Choice({
  chosen,
  disabled,
  onChoose,
  note,
  children,
}: {
  chosen: boolean
  disabled: boolean
  onChoose: () => void
  note?: string | undefined
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={chosen}
      // Not `disabled`: while the change is saved, that would lose the place of the keyboard.
      aria-disabled={disabled}
      onClick={() => {
        if (!disabled && !chosen) onChoose()
      }}
      className="flex min-h-9 w-full items-center gap-2 rounded-lg px-2 text-left text-sm text-foreground transition-colors hover:bg-elevated focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none aria-disabled:cursor-not-allowed aria-disabled:opacity-60"
    >
      {children}
      {note && <span className="ml-auto shrink-0 text-xs text-subtle tabular-nums">{note}</span>}
      <Check className={cn('size-4 shrink-0', note ? '' : 'ml-auto', !chosen && 'invisible')} />
    </button>
  )
}
