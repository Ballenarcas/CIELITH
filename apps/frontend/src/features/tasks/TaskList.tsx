import { useState, type ReactNode } from 'react'

import { Button } from '@/components/ui/Button'
import { useCurrentUser } from '@/features/auth/useAuth'
import { todayIn } from '@/lib/dates'
import { cn } from '@/lib/utils'

import type { Task, TaskListParams } from './api'
import { TaskDialog } from './TaskDialog'
import { TaskItem } from './TaskItem'
import { useTasks, useUpdateTask } from './useTasks'

interface TaskListProps {
  params: TaskListParams
  /** Accessible name of the list, e.g. "Due today". */
  label: string
  /** Shown when the query matches nothing. */
  empty: ReactNode
  className?: string
}

/** A self-contained task list: fetches, toggles completion and opens the editor. */
export function TaskList({ params, label, empty, className }: TaskListProps) {
  const { data: auth } = useCurrentUser()
  const tasks = useTasks(params)
  const update = useUpdateTask()
  const [editing, setEditing] = useState<Task | null>(null)

  const today = todayIn(auth?.settings.timezone)
  const toggle = (task: Task) =>
    update.mutate({ id: task.id, changes: { status: task.status === 'done' ? 'todo' : 'done' } })

  if (tasks.isPending) {
    return (
      <div role="status" className={cn('space-y-2 py-1', className)}>
        <span className="sr-only">Loading tasks…</span>
        {[0, 1, 2].map((i) => (
          <div key={i} aria-hidden className="h-9 animate-pulse rounded-lg bg-elevated/40" />
        ))}
      </div>
    )
  }

  if (tasks.isError && !tasks.data) {
    return (
      <div role="alert" className={cn('flex items-center justify-between gap-3 py-2', className)}>
        <p className="text-sm text-muted">Tasks could not be loaded.</p>
        <Button variant="secondary" size="sm" onClick={() => void tasks.refetch()}>
          Retry
        </Button>
      </div>
    )
  }

  const { items, total } = tasks.data
  return (
    <div className={className}>
      {items.length === 0 ? (
        empty
      ) : (
        <ul aria-label={label} className={cn('-mx-2', tasks.isPlaceholderData && 'opacity-60')}>
          {items.map((task) => (
            <li key={task.id}>
              <TaskItem
                task={task}
                today={today}
                locale={auth?.settings.locale}
                onToggle={toggle}
                onOpen={setEditing}
              />
            </li>
          ))}
        </ul>
      )}
      {total > items.length && (
        // shortcut: no paging UI inside lists, add "load more" when lists outgrow one page.
        <p className="pt-2 text-xs text-subtle">
          Showing {items.length} of {total}. Narrow the list with search or filters.
        </p>
      )}
      <TaskDialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        task={editing ?? undefined}
      />
    </div>
  )
}
