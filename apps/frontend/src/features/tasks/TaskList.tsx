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
  /** Splits the list under headings, side by side on a wide screen. A task goes to the first that takes it. */
  groups?: { title: string; has: (task: Task) => boolean }[]
}

/** A self-contained task list: fetches, toggles completion and opens the editor. */
export function TaskList({ params, label, empty, className, groups }: TaskListProps) {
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
  const list = (name: string, shown: Task[]) => (
    <ul aria-label={name} className={cn('-mx-2', tasks.isPlaceholderData && 'opacity-60')}>
      {shown.map((task) => (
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
  )
  return (
    <div className={className}>
      {items.length === 0 ? (
        empty
      ) : groups ? (
        <div
          role="group"
          aria-label={label}
          className="grid items-start gap-8 xl:grid-cols-3 xl:gap-12"
        >
          {groups.map(({ title }) => {
            const shown = items.filter((task) => groups.find((g) => g.has(task))?.title === title)
            return (
              <section key={title} className={cn(shown.length === 0 && 'max-xl:hidden')}>
                <h2 className="mb-3 border-b border-border pb-2 text-base font-medium text-foreground">
                  {title}
                </h2>
                {shown.length > 0 ? (
                  list(title, shown)
                ) : (
                  <p className="py-2 text-sm text-subtle">Nothing here.</p>
                )}
              </section>
            )
          })}
        </div>
      ) : (
        list(label, items)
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
