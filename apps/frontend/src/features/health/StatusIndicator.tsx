import { cn } from '@/lib/utils'

import { useHealth } from './useHealth'

const LABELS = {
  checking: 'Checking…',
  online: 'All systems operational',
  offline: 'Backend unavailable',
} as const

export function StatusIndicator() {
  const { data, isPending, isError } = useHealth()

  const state = isPending ? 'checking' : isError || data?.status !== 'ok' ? 'offline' : 'online'

  return (
    <div
      role="status"
      className={cn(
        'inline-flex w-fit items-center gap-2 text-xs text-subtle',
        state !== 'online' &&
          'rounded-full border border-border bg-elevated/40 px-3 py-1.5 text-muted',
      )}
    >
      <span
        aria-hidden
        className={cn(
          'size-1.5 rounded-full',
          state === 'online' && 'bg-success',
          state === 'offline' && 'bg-danger',
          state === 'checking' && 'animate-pulse bg-subtle',
        )}
      />
      {LABELS[state]}
    </div>
  )
}
