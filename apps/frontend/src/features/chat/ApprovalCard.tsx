import { useEffect, useState } from 'react'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { useCurrentUser } from '@/features/auth/useAuth'
import { formatDateTime } from '@/lib/dates'

import type { Approval } from './api'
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

/** Every value that would run; the id is left out because the title names its item. */
function details({ args }: Approval): [string, string][] {
  return Object.entries(args)
    .filter(([key]) => key !== 'id')
    .map(([key, value]) => [
      key.replaceAll('_', ' '),
      value === null ? '(cleared)' : typeof value === 'string' ? value : JSON.stringify(value),
    ])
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
  const reason = decide.data?.error
  const failure = decide.error instanceof ApiError ? decide.error.message : undefined
  return (
    <li className="flex w-full flex-col gap-2 rounded-lg border border-border bg-elevated px-3 py-2.5 text-xs text-muted">
      <p className="min-w-0 text-sm font-medium break-words text-foreground">{text}</p>
      {approval.provenance !== 'owner' && (
        <p className="text-warning">
          Asked after reading your {approval.provenance.replace('+', ' and ')}, which can contain
          text written by other people. Check that you want this.
        </p>
      )}
      {details(approval).length > 0 && (
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
          {details(approval).map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-subtle">{key}</dt>
              <dd className="break-words whitespace-pre-wrap text-foreground/90">{value}</dd>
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
