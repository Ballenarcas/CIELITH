import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { EmptyState } from '@/components/ui/EmptyState'
import { AlertTriangle, History, ShieldAlert, ShieldCheck } from '@/components/ui/icons'
import { PageHeader } from '@/components/ui/PageHeader'
import type { Activity } from '@/features/activity/api'
import { useActivity, useActivityCheck } from '@/features/activity/useActivity'
import { useCurrentUser } from '@/features/auth/useAuth'
import { provenanceText } from '@/features/chat/api'
import { formatDateTime } from '@/lib/dates'

const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

const DONE: Record<string, string> = {
  create: 'Created',
  update: 'Updated',
  delete: 'Deleted',
  send: 'Sent',
}

const OUTCOME: Record<string, string> = {
  approved: 'You approved',
  denied: 'You rejected',
  expired: 'You decided too late',
  blocked: 'Stopped, because it was not what you were shown',
  failed: 'Approved, but it could not be done',
  unknown: 'Approved, but nobody knows if it was done',
}

/** One entry in words, e.g. `Asked to delete task “Pay rent”`. */
function describe({ action, outcome, entity, label }: Activity): string {
  const name = label ? ` “${label}”` : ''
  if (action === 'undo') return `You undid a change to ${entity ?? 'an item'}${name}`
  const [verb = '', ...rest] = action.split('_')
  const item = `${rest.join(' ')}${name}`
  if (outcome === 'executed') return `${DONE[verb] ?? verb} ${item}`
  if (outcome === 'proposed') return `Asked to ${verb} ${item}`
  return `${OUTCOME[outcome] ?? outcome}: ${verb} ${item}`
}

export function ActivityPage() {
  const { data: auth } = useCurrentUser()
  const activity = useActivity()
  const items = activity.data

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Activity"
        description="What the assistant changed or asked to change, and what you decided. Nothing here can be edited or deleted."
      />
      <LogStatus />

      {activity.isPending ? (
        <p role="status" className="text-sm text-subtle">
          Loading activity…
        </p>
      ) : !items ? (
        <Card className="p-6">
          <EmptyState
            icon={AlertTriangle}
            title="Activity could not be loaded"
            description="Check your connection and try again."
            action={
              <Button variant="secondary" size="sm" onClick={() => void activity.refetch()}>
                Retry
              </Button>
            }
          />
        </Card>
      ) : items.length === 0 ? (
        <Card className="p-6 sm:p-8">
          <EmptyState
            icon={History}
            title="No activity yet"
            description="When the assistant changes something for you, it is written down here."
          />
        </Card>
      ) : (
        <>
          <ul aria-label="Activity" className="divide-y divide-border border-y border-border">
            {items.map((item) => (
              <li
                key={item.seq}
                className="flex flex-col gap-1 px-2 py-3 sm:flex-row sm:items-baseline sm:gap-4"
              >
                <span className="min-w-0 flex-1 text-sm break-words text-foreground">
                  {describe(item)}
                </span>
                {provenanceText(item.provenance) && (
                  <Badge variant="warning" className="self-start">
                    {sentence(provenanceText(item.provenance))}
                  </Badge>
                )}
                <time
                  dateTime={item.created_at}
                  className="shrink-0 text-xs text-subtle sm:order-first sm:w-36"
                >
                  {formatDateTime(item.created_at, auth?.settings.locale, auth?.settings.timezone)}
                </time>
              </li>
            ))}
          </ul>
          {activity.isFetchNextPageError && (
            <p role="alert" className="text-sm text-danger">
              Older activity could not be loaded. Try again.
            </p>
          )}
          {activity.hasNextPage && (
            <Button
              variant="secondary"
              className="self-center"
              disabled={activity.isFetchingNextPage}
              onClick={() => void activity.fetchNextPage()}
            >
              {activity.isFetchingNextPage ? 'Loading…' : 'Show older'}
            </Button>
          )}
        </>
      )}
    </div>
  )
}

function LogStatus() {
  const check = useActivityCheck()
  if (check.isPending) return null
  if (check.isError) {
    return (
      <p role="status" className="text-sm text-warning">
        The log could not be checked.
      </p>
    )
  }
  return check.data ? (
    <p role="status" className="flex items-start gap-2 text-sm text-muted">
      <ShieldCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-success" />
      Log intact: no entry has been altered since it was written.
    </p>
  ) : (
    <p role="alert" className="flex items-start gap-2 text-sm text-danger">
      <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
      <span>
        The log does not match its hashes: an entry was altered or removed. Run{' '}
        <code>python -m app.cli verify-audit</code> on the server to see which one.
      </span>
    </p>
  )
}
