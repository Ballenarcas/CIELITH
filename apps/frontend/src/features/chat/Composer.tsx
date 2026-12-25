import { useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'

import { ArrowUp, Square } from '@/components/ui/icons'

import { MESSAGE_MAX_LENGTH } from './api'

interface ComposerProps {
  /** Resolves to false when nothing was sent, in which case the text is kept. */
  onSend: (content: string) => Promise<boolean>
  onStop: () => void
  isStreaming: boolean
  /** Why sending is unavailable (missing API key, budget reached), if it is. */
  disabledReason?: string | undefined
  autoFocus?: boolean
  /** Next to the send button. It works even when sending is unavailable. */
  children?: ReactNode
}

export function Composer({
  onSend,
  onStop,
  isStreaming,
  disabledReason,
  autoFocus,
  children,
}: ComposerProps) {
  const [value, setValue] = useState('')
  const canSend = value.trim() !== '' && !isStreaming && !disabledReason

  const submit = async (event?: FormEvent) => {
    event?.preventDefault()
    if (!canSend) return
    const content = value.trim()
    setValue('')
    const sent = await onSend(content)
    if (!sent) setValue((current) => current || content)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends; Shift+Enter makes a new line. Ignore Enter while an IME is composing.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      void submit()
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)} className="mx-auto w-full max-w-3xl pt-2">
      <div className="relative rounded-xl border border-border bg-surface px-3 py-2 transition-colors focus-within:border-accent">
        <textarea
          value={value}
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={onKeyDown}
          rows={1}
          maxLength={MESSAGE_MAX_LENGTH}
          aria-label="Message"
          placeholder={disabledReason ?? 'Message the assistant'}
          disabled={Boolean(disabledReason)}
          autoFocus={autoFocus}
          enterKeyHint="send"
          className="block max-h-48 min-h-[2.25rem] w-full resize-none bg-transparent py-1.5 text-sm leading-6 text-foreground outline-none [field-sizing:content] placeholder:text-subtle disabled:cursor-not-allowed disabled:opacity-70"
        />
        <div className="flex items-center justify-end gap-2">
          {children}
          {isStreaming ? (
            <button
              type="button"
              onClick={onStop}
              aria-label="Stop generating"
              title="Stop"
              className="grid size-9 shrink-0 place-items-center rounded-lg border border-border bg-elevated text-foreground transition-colors hover:border-danger/40 hover:text-danger focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
            >
              <Square className="size-3.5 fill-current" aria-hidden />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!canSend}
              aria-label="Send message"
              title="Send (Enter). Shift+Enter starts a new line."
              className="grid size-9 shrink-0 place-items-center rounded-lg bg-accent text-background transition-colors hover:bg-accent-hover focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:ring-offset-2 focus-visible:ring-offset-background focus-visible:outline-none disabled:pointer-events-none disabled:opacity-40"
            >
              <ArrowUp className="size-4" aria-hidden />
            </button>
          )}
        </div>
      </div>
    </form>
  )
}
