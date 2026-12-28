import { useId, type ReactNode } from 'react'

import { CopyButton } from '@/components/ui/CopyButton'
import { MarkdownContent } from '@/components/ui/MarkdownContent'

import type { Message } from './api'

const STATUS_NOTE: Partial<Record<Message['status'], string>> = {
  truncated: 'Cut off at the output limit',
  interrupted: 'Stopped before it finished',
  error: 'Incomplete: the provider failed',
}

interface MessageBubbleProps {
  role: Message['role']
  content: string
  status?: Message['status']
  /** A reply still being generated. */
  streaming?: boolean
  /** What the reply did or asks to do. Before the text, which is written after it. */
  cards?: ReactNode
  /** Controls shown under a stored message, e.g. "Save to memory". */
  actions?: ReactNode
}

export function MessageBubble({
  role,
  content,
  status = 'completed',
  streaming,
  cards,
  actions,
}: MessageBubbleProps) {
  const contentId = useId()
  const note = STATUS_NOTE[status]

  if (role === 'user') {
    return (
      <li className="message flex flex-col items-end gap-1">
        <div className="max-w-[85%] rounded-xl bg-elevated px-3.5 py-2 text-sm leading-6 break-words whitespace-pre-wrap text-foreground">
          <span className="sr-only">You: </span>
          {content}
        </div>
        {actions && <div className="message-actions">{actions}</div>}
      </li>
    )
  }

  return (
    <li className="message flex justify-start">
      <div className="max-w-full min-w-0 text-sm break-words text-foreground/90 sm:max-w-[92%]">
        <span className="sr-only">Assistant: </span>
        {cards && <div className="mb-2 empty:hidden">{cards}</div>}
        {content ? (
          <div id={contentId}>
            <MarkdownContent content={content} />
          </div>
        ) : (
          <span className="text-subtle">Thinking…</span>
        )}
        {streaming && content && (
          <span
            aria-hidden
            className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-accent/70 align-middle"
          />
        )}
        {note && (
          <p className="mt-2 text-xs text-warning">
            <span aria-hidden>⚠ </span>
            {note}
          </p>
        )}
        {!streaming && (content || actions) && (
          <div className="message-actions mt-1 -ml-2 flex flex-wrap items-center gap-2">
            {content && <CopyButton targetId={contentId} label="Copy" />}
            {actions}
          </div>
        )}
      </div>
    </li>
  )
}
