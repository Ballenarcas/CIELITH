import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'

import type { Action } from './api'
import { useActions, useUndoAction } from './useChat'

const VERB = { create: 'Created', update: 'Updated', delete: 'Deleted' } as const

function describe(action: Action): string {
  const changed =
    action.operation === 'update' && action.fields.length > 0
      ? ` (${action.fields.map((f) => f.replaceAll('_', ' ')).join(', ')})`
      : ''
  return `${VERB[action.operation]} ${action.entity} “${action.label}”${changed}`
}

function ActionCard({ action }: { action: Action }) {
  const undo = useUndoAction()
  const text = describe(action)
  const failure = undo.error instanceof ApiError ? undo.error.message : undefined
  return (
    <li className="flex w-full flex-wrap items-center gap-2 rounded-lg border border-border bg-elevated px-3 py-1.5 text-xs text-muted">
      <span className="min-w-0 break-words">{text}</span>
      {action.undone_at ? (
        <span className="text-subtle">Undone</span>
      ) : (
        <Button
          variant="secondary"
          size="sm"
          aria-label={`Undo: ${text}`}
          disabled={undo.isPending}
          onClick={() => undo.mutate(action.id)}
        >
          Undo
        </Button>
      )}
      {undo.isError && (
        <span role="alert" className="basis-full text-warning">
          {failure ?? 'Could not undo this change.'}
        </span>
      )}
    </li>
  )
}

/**
 * The changes the assistant made in one reply. `messageId` null selects those not tied to a
 * stored reply (still streaming, or the reply was not stored).
 */
export function ActionCards({
  conversationId,
  messageId,
}: {
  conversationId: string | undefined
  messageId: string | null
}) {
  const mine = useActions(conversationId).data?.filter((a) => a.message_id === messageId)
  if (!mine?.length) return null
  const list = (
    <ul aria-label="Changes made by the assistant" className="flex w-full flex-col gap-1.5">
      {mine.map((action) => (
        <ActionCard key={action.id} action={action} />
      ))}
    </ul>
  )
  // Unattached cards sit in the message list itself, after the last message.
  return messageId === null ? <li>{list}</li> : list
}
