import { useEffect, useState } from 'react'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { useCurrentUser } from '@/features/auth/useAuth'
import { formatDateTime, formatDay } from '@/lib/dates'

import { provenanceText, type Approval } from './api'
import { useDecideApproval } from './useChat'

const CLOSED: Partial<Record<Approval['status'], string>> = {
  denied: 'Rejected. Nothing changed.',
  expired: 'Expired. Nothing changed. Ask again if you still want it.',
  failed: 'Approved, but it could not be done. Nothing changed.',
}

/** e.g. `delete_task` on “Pay rent” -> `Delete task “Pay rent”`. */
function describe({ tool, label, args }: Approval): string {
  const words = tool.replaceAll('_', ' ')
  const name = label ?? args.title ?? args.text
  return words[0]!.toUpperCase() + words.slice(1) + (typeof name === 'string' ? ` “${name}”` : '')
}

function show(key: string, value: unknown, locale: string | undefined): string {
  if (typeof value !== 'string') return JSON.stringify(value)
  if (key === 'due_date') return formatDay(value, locale)
  // A local time without a zone: as UTC it is shown as it is written.
  if (key === 'at' && !Number.isNaN(Date.parse(`${value}Z`))) {
    return formatDateTime(`${value}Z`, locale, 'UTC')
  }
  return value
}

interface Detail {
  name: string
  /** What the item has now. Undefined if this does not change an item. */
  before: string | undefined
  after: string
}

/** Every value that would run; the id is left out because the title names its item. */
function details({ args, before }: Approval, locale: string | undefined): Detail[] {
  return Object.entries(args)
    .filter(([key]) => key !== 'id')
    .map(([key, value]) => ({
      name: key.replaceAll('_', ' '),
      before:
        before === null
          ? undefined
          : before[key] == null
            ? '(empty)'
            : show(key, before[key], locale),
      after: value === null ? '(cleared)' : show(key, value, locale),
    }))
}

/** True once `iso` has passed, without waiting for a refetch. */
function useHasPassed(iso: string): boolean {
  const [passed, setPassed] = useState(() => Date.parse(iso) <= Date.now())
  useEffect(() => {
    const timer = setTimeout(() => setPassed(true), Math.max(0, Date.parse(iso) - Date.now()))
    return () => clearTimeout(timer)
  }, [iso])
  return passed
}

/** A change the assistant asked for. Nothing happens until the owner approves it. */
export function ApprovalCard({ approval }: { approval: Approval }) {
  const { data: auth } = useCurrentUser()
  const decide = useDecideApproval()
  const late = useHasPassed(approval.expires_at)
  const status = approval.status === 'pending' && late ? 'expired' : approval.status
  const text = describe(approval)
  const why = provenanceText(approval.provenance)
  const values = details(approval, auth?.settings.locale)
  const reason = decide.data?.error
  const failure = decide.error instanceof ApiError ? decide.error.message : undefined
  return (
    <li className="flex w-full flex-col gap-2 rounded-lg border border-border bg-surface px-3 py-2.5 text-xs text-muted">
      <p className="min-w-0 text-sm font-medium break-words text-foreground">{text}</p>
      {why && (
        <p className="text-warning">
          Asked {why}, so it may come from somebody else. Check that you want this.
        </p>
      )}
      {values.length > 0 && (
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
          {values.map(({ name, before, after }) => (
            <div key={name} className="contents">
              <dt className="text-subtle">{name}</dt>
              <dd className="break-words whitespace-pre-wrap text-foreground/90">
                {before !== undefined && before !== after && (
                  <del className="block text-subtle">
                    <span className="sr-only">Now: </span>
                    {before}
                  </del>
                )}
                {after}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {status === 'pending' ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={approval.tier === 'L2' ? 'danger' : 'primary'}
            size="sm"
            aria-label={`Approve: ${text}`}
            disabled={decide.isPending}
            onClick={() => decide.mutate({ approval, decision: 'approve' })}
          >
            Approve
          </Button>
          <Button
            variant="secondary"
            size="sm"
            aria-label={`Reject: ${text}`}
            disabled={decide.isPending}
            onClick={() => decide.mutate({ approval, decision: 'deny' })}
          >
            Reject
          </Button>
          <span className="text-subtle">
            Expires{' '}
            {formatDateTime(approval.expires_at, auth?.settings.locale, auth?.settings.timezone)}
          </span>
        </div>
      ) : (
        <p role="status">
          {CLOSED[status]}
          {reason && ` ${reason}`}
        </p>
      )}
      {decide.isError && (
        <p role="alert" className="text-warning">
          {failure ?? 'Could not save your decision. Try again.'}
        </p>
      )}
    </li>
  )
}
