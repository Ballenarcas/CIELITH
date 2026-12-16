import { ArrowUp, Square } from 'lucide-react'
import { useState, type FormEvent, type KeyboardEvent } from 'react'

import { cn } from '@/lib/utils'

import { MESSAGE_MAX_LENGTH } from './api'

interface ComposerProps {
  /** Resolves to false when nothing was sent, in which case the text is kept. */
  onSend: (content: string) => Promise<boolean>
  onStop: () => void
  isStreaming: boolean
  /** Why sending is unavailable (missing API key, budget reached), if it is. */
  disabledReason?: string | undefined
  autoFocus?: boolean
}

export function Composer({
  onSend,
  onStop,
  isStreaming,
  disabledReason,
  autoFocus,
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
    <form onSubmit={(event) => void submit(event)} className="border-t border-border/70 p-3 sm:p-4">
      <div
        className={cn(
          'flex items-end gap-2 rounded-xl border border-border bg-background px-3 py-2 transition-colors focus-within:border-accent/60',
          disabledReason && 'opacity-70',
        )}
      >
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
          className="max-h-48 min-h-[2.25rem] flex-1 resize-none bg-transparent py-1.5 text-sm leading-6 text-foreground outline-none [field-sizing:content] placeholder:text-subtle disabled:cursor-not-allowed"
        />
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
            title="Send (Enter)"
            className="liquid-glass-primary grid size-9 shrink-0 place-items-center rounded-xl transition-[background-color,transform] duration-150 active:scale-[0.98] focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:ring-offset-2 focus-visible:ring-offset-background focus-visible:outline-none disabled:pointer-events-none disabled:opacity-40"
          >
            <ArrowUp className="size-4" aria-hidden />
          </button>
        )}
      </div>
      <p className="mt-2 px-1 text-xs text-subtle">
        <kbd className="rounded border border-border bg-elevated px-1 py-0.5 font-mono text-[10px] text-muted">
          Enter
        </kbd>{' '}
        to send ·{' '}
        <kbd className="rounded border border-border bg-elevated px-1 py-0.5 font-mono text-[10px] text-muted">
          Shift+Enter
        </kbd>{' '}
        for a new line
      </p>
    </form>
  )
}
