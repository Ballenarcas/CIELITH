import { CalendarDays, Check } from '@/components/ui/icons'
import { describeDue } from '@/lib/dates'
import { cn } from '@/lib/utils'

import type { Task } from './api'

const DUE_TONE = {
  overdue: 'text-danger',
  today: 'text-accent',
  soon: 'text-muted',
  later: 'text-subtle',
} as const

interface TaskItemProps {
  task: Task
  today: string
  locale?: string | undefined
  onToggle: (task: Task) => void
  onOpen: (task: Task) => void
}

export function TaskItem({ task, today, locale, onToggle, onOpen }: TaskItemProps) {
  const done = task.status === 'done'
  const due = task.due_date ? describeDue(task.due_date, today, locale) : null

  return (
    <div className="group flex items-start gap-3 rounded-lg px-2 py-2 transition-colors hover:bg-white/[0.03]">
      <button
        type="button"
        role="checkbox"
        aria-checked={done}
        aria-label={done ? `Mark “${task.title}” as not done` : `Mark “${task.title}” as done`}
        onClick={() => onToggle(task)}
        // The button is larger than the visible circle so it is easy to hit on touch screens.
        className="group/check -m-2 grid size-9 shrink-0 place-items-center rounded-full focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
      >
        <span
          className={cn(
            'grid size-5 place-items-center rounded-md border transition-colors',
            done
              ? 'border-accent bg-accent text-background'
              : task.priority === 'high'
                ? 'border-danger/70 text-transparent group-hover/check:bg-danger/10 group-hover/check:text-danger/70'
                : 'border-subtle/70 text-transparent group-hover/check:border-accent group-hover/check:text-accent/70',
          )}
        >
          <Check className="size-3" strokeWidth={1.5} aria-hidden />
        </span>
      </button>

      <button
        type="button"
        onClick={() => onOpen(task)}
        className="min-w-0 flex-1 rounded-md text-left focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
      >
        <span
          className={cn(
            'block text-sm break-words transition-colors',
            done ? 'text-subtle line-through' : 'text-foreground',
          )}
        >
          {task.title}
        </span>
        {(due ?? (task.status === 'in_progress' || task.priority === 'high')) && (
          <span className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-subtle">
            {due && (
              <span
                className={cn('inline-flex items-center gap-1', !done && DUE_TONE[due.tone])}
                title={task.due_date ?? undefined}
              >
                <CalendarDays className="size-3" aria-hidden />
                {due.tone === 'overdue' && !done && <span className="sr-only">Overdue: </span>}
                {due.label}
              </span>
            )}
            {task.status === 'in_progress' && <span className="text-accent">In progress</span>}
            {task.priority === 'high' && !done && (
              <span className="text-danger">High priority</span>
            )}
          </span>
        )}
      </button>
    </div>
  )
}
