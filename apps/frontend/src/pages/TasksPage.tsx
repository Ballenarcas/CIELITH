import { useSearchParams } from 'react-router-dom'

import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { CalendarCheck, CheckCircle2, ListTodo, Plus, Search, SearchX } from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { PageHeader } from '@/components/ui/PageHeader'
import { useCurrentUser } from '@/features/auth/useAuth'
import type { Task, TaskListParams } from '@/features/tasks/api'
import { QuickAddTask } from '@/features/tasks/QuickAddTask'
import { TaskDialog } from '@/features/tasks/TaskDialog'
import { TaskList } from '@/features/tasks/TaskList'
import { useTask } from '@/features/tasks/useTasks'
import { addDays, todayIn } from '@/lib/dates'
import { useDebounced } from '@/lib/useDebounced'
import { cn } from '@/lib/utils'

const VIEWS = [
  { id: 'open', label: 'Open' },
  { id: 'today', label: 'Today' },
  { id: 'upcoming', label: 'Upcoming' },
  { id: 'done', label: 'Done' },
] as const
type ViewId = (typeof VIEWS)[number]['id']

const EMPTY: Record<ViewId, { icon: typeof ListTodo; title: string; description: string }> = {
  open: {
    icon: ListTodo,
    title: 'No open tasks',
    description: 'Capture the next thing on your mind in the box above.',
  },
  today: {
    icon: CalendarCheck,
    title: 'Nothing for today',
    description: 'Overdue tasks, those due today and those in progress will show up here.',
  },
  upcoming: {
    icon: CalendarCheck,
    title: 'Nothing scheduled ahead',
    description: 'Tasks with a due date after today will show up here.',
  },
  done: {
    icon: CheckCircle2,
    title: 'No completed tasks yet',
    description: 'Tick a task off and it will be kept here.',
  },
}

export function TasksPage() {
  const { data: auth } = useCurrentUser()
  const [params, setParams] = useSearchParams()
  const view: ViewId = VIEWS.find((v) => v.id === params.get('view'))?.id ?? 'open'
  const q = params.get('q') ?? ''
  const taskId = params.get('task')
  const isCreating = params.get('new') === '1'

  const linked = useTask(taskId)
  const search = useDebounced(q.trim())
  const today = todayIn(auth?.settings.timezone)

  const update = (changes: Record<string, string | undefined>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    setParams(next, { replace: true })
  }

  const byView: Record<ViewId, TaskListParams> = {
    open: { open: true },
    today: { open: true, due_to: today, or_in_progress: true },
    upcoming: { open: true, due_from: addDays(today, 1) },
    done: { status: 'done' },
  }
  const listParams: TaskListParams = {
    ...byView[view],
    q: search || undefined,
    limit: 100,
  }
  const empty = EMPTY[view]
  // The whole list at once, in the order in which it has to be done.
  const groups = [
    {
      title: 'Today',
      has: (task: Task) =>
        task.status === 'in_progress' || (task.due_date !== null && task.due_date <= today),
    },
    { title: 'Later', has: (task: Task) => task.due_date !== null },
    { title: 'No date', has: () => true },
  ]
  const quickDefaults = view === 'today' ? { due_date: today } : {}

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Tasks"
        actions={
          <Button onClick={() => update({ new: '1' })}>
            <Plus className="size-4" aria-hidden />
            New task
          </Button>
        }
      />

      <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div
          role="group"
          aria-label="Task view"
          className="flex shrink-0 gap-1 overflow-x-auto rounded-lg border border-border bg-surface p-1"
        >
          {VIEWS.map(({ id, label }) => (
            <button
              key={id}
              type="button"
              aria-pressed={view === id}
              onClick={() => update({ view: id === 'open' ? undefined : id })}
              className={cn(
                'h-8 flex-1 rounded-md px-3 text-xs font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none lg:flex-none',
                view === id ? 'bg-elevated text-foreground' : 'text-muted hover:text-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>
        {view !== 'done' && (
          <QuickAddTask
            defaults={quickDefaults}
            placeholder={view === 'today' ? 'Add a task for today and press Enter' : undefined}
            className="lg:min-w-0 lg:flex-1"
          />
        )}
        <div className="relative w-full sm:w-56">
          <Search
            aria-hidden
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle"
          />
          <Input
            type="search"
            aria-label="Search tasks"
            placeholder="Search by title"
            maxLength={200}
            value={q}
            onChange={(e) => update({ q: e.target.value })}
            className="pl-9"
          />
        </div>
      </div>

      <div>
        <TaskList
          params={listParams}
          {...(view === 'open' && { groups })}
          label={`${VIEWS.find((v) => v.id === view)?.label ?? ''} tasks`}
          empty={
            <div className="px-1 py-6">
              {search ? (
                <EmptyState
                  icon={SearchX}
                  title="No matching tasks"
                  description="Try a different search."
                  action={
                    <Button variant="secondary" size="sm" onClick={() => update({ q: undefined })}>
                      Clear search
                    </Button>
                  }
                />
              ) : (
                <EmptyState icon={empty.icon} title={empty.title} description={empty.description} />
              )}
            </div>
          }
        />
      </div>

      <TaskDialog
        open={isCreating}
        onClose={() => update({ new: undefined })}
        defaults={quickDefaults}
      />
      {/* Deep link (?task=id), used by search and the command palette. */}
      <TaskDialog
        open={Boolean(taskId) && linked.data !== undefined}
        onClose={() => update({ task: undefined })}
        task={linked.data}
      />
    </div>
  )
}
