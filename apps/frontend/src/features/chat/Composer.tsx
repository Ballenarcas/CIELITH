import { useRef, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'

import { ArrowUp, Microphone, Soundwave, Square } from '@/components/ui/icons'
import { useDraft } from '@/lib/drafts'
import { cn } from '@/lib/utils'

import { MESSAGE_MAX_LENGTH } from './api'
import { canRecord } from './microphone'
import { useDictation } from './useDictation'

interface ComposerProps {
  /** What is written here is kept under this name (`lib/drafts`). */
  draftKey: string
  onSend: (content: string) => void
  onStop: () => void
  isStreaming: boolean
  /** Only one reply is written at a time, and it is that of another conversation. */
  busyElsewhere: boolean
  /** Why sending is unavailable (missing API key, budget reached), if it is. */
  disabledReason?: string | undefined
  autoFocus?: boolean
  /** The longest recording it takes, in seconds. Without it there is no microphone. */
  dictationSeconds?: number | undefined
  /** Start talking without hands. It needs the same as the microphone. */
  onTalk: () => void
  /** Next to the send button. It works even when sending is unavailable. */
  children?: ReactNode
}

const formatSeconds = (seconds: number) =>
  `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`

export function Composer({
  draftKey,
  onSend,
  onStop,
  isStreaming,
  busyElsewhere,
  disabledReason,
  autoFocus,
  dictationSeconds,
  onTalk,
  children,
}: ComposerProps) {
  const [draft, setDraft] = useDraft(draftKey)
  const value = draft ?? ''
  const box = useRef<HTMLTextAreaElement>(null)
  const dictation = useDictation(dictationSeconds ?? 0, (text) => {
    setDraft((current) =>
      [current?.trimEnd(), text].filter(Boolean).join(' ').slice(0, MESSAGE_MAX_LENGTH),
    )
    box.current?.focus()
  })
  const recording = dictation.state === 'recording'
  const cannotAsk = isStreaming || busyElsewhere || Boolean(disabledReason)
  const canSend = value.trim() !== '' && !cannotAsk && dictation.state === 'idle'

  const submit = (event?: FormEvent) => {
    event?.preventDefault()
    if (!canSend) return
    setDraft(null)
    onSend(value.trim())
  }

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends; Shift+Enter makes a new line. Ignore Enter while an IME is composing.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <form onSubmit={submit} className="mx-auto w-full max-w-3xl pt-2">
      {dictation.error && (
        <p role="alert" className="mb-2 text-sm text-danger">
          {dictation.error}
        </p>
      )}
      <div className="relative rounded-xl border border-border bg-surface px-3 py-2 transition-colors focus-within:border-accent">
        <textarea
          ref={box}
          value={value}
          onChange={(event) => setDraft(event.target.value)}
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
          {dictationSeconds !== undefined && canRecord() && (
            <>
              <span role="status" className="text-xs text-muted">
                {dictation.state === 'working' && 'Transcribing…'}
                {recording && <span className="sr-only">Recording</span>}
              </span>
              {recording && (
                <span className="text-xs text-danger tabular-nums">
                  {formatSeconds(dictation.seconds)}
                  <span className="max-sm:hidden"> / {formatSeconds(dictationSeconds)}</span>
                </span>
              )}
              <button
                type="button"
                onClick={() => (recording ? dictation.stop() : void dictation.start())}
                disabled={!recording && (dictation.state !== 'idle' || Boolean(disabledReason))}
                aria-label={recording ? 'Stop recording' : 'Dictate'}
                title={recording ? 'Stop and turn it into text' : 'Dictate'}
                className={cn(
                  'grid size-9 shrink-0 place-items-center rounded-lg transition-colors focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-40',
                  recording
                    ? 'bg-danger/15 text-danger hover:bg-danger/25'
                    : 'text-muted hover:bg-white/5 hover:text-foreground',
                )}
              >
                {recording ? (
                  <Square className="size-3.5 fill-current" aria-hidden />
                ) : (
                  <Microphone className="size-5" aria-hidden />
                )}
              </button>
              {!recording && (
                <button
                  type="button"
                  onClick={onTalk}
                  disabled={dictation.state !== 'idle' || cannotAsk}
                  aria-label="Talk without hands"
                  title="Talk without hands: it answers aloud"
                  className="grid size-9 shrink-0 place-items-center rounded-lg text-muted transition-colors hover:bg-white/5 hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-40"
                >
                  <Soundwave className="size-5" aria-hidden />
                </button>
              )}
            </>
          )}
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
