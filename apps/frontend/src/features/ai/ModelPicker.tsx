import { ChevronDown } from 'lucide-react'
import { Link } from 'react-router-dom'

import { Select } from '@/components/ui/Select'

import { modelOption, type AiSettings } from './api'

const optionValue = (provider: string, model: string) => `${provider}/${model}`

/** Switches the account's model without leaving the chat. Only usable models can be chosen. */
export function ModelPicker({
  settings,
  disabled,
  onChange,
}: {
  settings: AiSettings | undefined
  disabled: boolean
  onChange: (selection: { provider: string; model: string }) => void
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

  return (
    // The native select lies invisibly over the name: closed it shows only the model, and its
    // list adds the prices.
    <div
      title="Changes the model for every conversation, from the next message"
      className="relative -ml-1.5 inline-flex max-w-full items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-subtle transition-colors focus-within:ring-2 focus-within:ring-accent/70 hover:bg-white/5 hover:text-foreground has-disabled:opacity-60"
    >
      <span aria-hidden className="truncate">
        {current?.model.label ?? settings.model}
      </span>
      <ChevronDown className="size-3.5 shrink-0" aria-hidden />
      <Select
        aria-label="Model"
        value={optionValue(settings.provider, settings.model)}
        disabled={disabled}
        onChange={(event) => {
          const choice = choices.find(
            ({ provider, model }) => optionValue(provider.id, model.id) === event.target.value,
          )
          if (choice) onChange({ provider: choice.provider.id, model: choice.model.id })
        }}
        className="absolute inset-0 h-full opacity-0"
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
      </Select>
    </div>
  )
}
