import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { ChevronDown } from '@/components/ui/icons'
import { Select } from '@/components/ui/Select'

import { modelOption, type AiSettings, type AiSettingsChanges } from './api'

const optionValue = (provider: string, model: string) => `${provider}/${model}`

/** Switches the account's model, and how much it thinks, without leaving the chat. */
export function ModelPicker({
  settings,
  disabled,
  onChange,
}: {
  settings: AiSettings | undefined
  disabled: boolean
  onChange: (changes: AiSettingsChanges) => void
}) {
  const choices = (settings?.providers ?? []).flatMap((provider) =>
    provider.models
      // An unusable stored selection stays listed, so the control never shows another model.
      .filter(
        (model) =>
          model.available || (provider.id === settings?.provider && model.id === settings.model),
      )
      .map((model) => ({ provider, model })),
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

  const current = choices.find(
    ({ provider, model }) => provider.id === settings.provider && model.id === settings.model,
  )

  const efforts = current?.model.available ? (current.model.reasoning_efforts ?? []) : []
  const effort = efforts.find((level) => level === settings.reasoning_effort)
  const usual = current?.model.default_reasoning_effort

  return (
    <div className="flex min-w-0 items-center gap-3">
      <QuietSelect
        label="Model"
        hint="Changes the model for every conversation, from the next message"
        shown={current?.model.label ?? settings.model}
        value={optionValue(settings.provider, settings.model)}
        disabled={disabled}
        onChange={(value) => {
          const choice = choices.find(
            ({ provider, model }) => optionValue(provider.id, model.id) === value,
          )
          if (choice) onChange({ provider: choice.provider.id, model: choice.model.id })
        }}
      >
        {choices.map(({ provider, model }) => (
          <option
            key={optionValue(provider.id, model.id)}
            value={optionValue(provider.id, model.id)}
            disabled={!model.available}
          >
            {modelOption(model)}
          </option>
        ))}
      </QuietSelect>
      {efforts.length > 0 && (
        <QuietSelect
          label="Effort"
          hint="How much the model thinks before it answers. More is slower and costs more"
          shown={`Effort: ${effortName(effort ?? 'default')}`}
          value={effort ?? ''}
          disabled={disabled}
          onChange={(value) => onChange({ reasoning_effort: value || null })}
        >
          <option value="">{usual ? `Default (${effortName(usual)})` : 'Default'}</option>
          {efforts.map((level) => (
            <option key={level} value={level}>
              {effortName(level)}
            </option>
          ))}
        </QuietSelect>
      )}
    </div>
  )
}

const effortName = (level: string) => (level === 'xhigh' ? 'extra high' : level)

/** A native select that lies invisibly over a short text, so closed it takes little room. */
function QuietSelect({
  label,
  hint,
  shown,
  value,
  disabled,
  onChange,
  children,
}: {
  label: string
  hint: string
  shown: string
  value: string
  disabled: boolean
  onChange: (value: string) => void
  children: ReactNode
}) {
  return (
    <div
      title={hint}
      className="relative -ml-1.5 inline-flex min-w-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-subtle transition-colors focus-within:ring-2 focus-within:ring-accent/70 hover:bg-white/5 hover:text-foreground has-disabled:opacity-60"
    >
      <span aria-hidden className="truncate">
        {shown}
      </span>
      <ChevronDown className="size-3.5 shrink-0" aria-hidden />
      <Select
        aria-label={label}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="absolute inset-0 h-full opacity-0"
      >
        {children}
      </Select>
    </div>
  )
}
