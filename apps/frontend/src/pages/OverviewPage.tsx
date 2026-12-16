import {
  ArrowRight,
  CalendarCheck,
  CalendarClock,
  ListTodo,
  MessageSquare,
  Plus,
  Sunrise,
  type LucideIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { buttonVariants } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { EmptyState } from '@/components/ui/EmptyState'
import { useCurrentUser } from '@/features/auth/useAuth'
import { StatusIndicator } from '@/features/health/StatusIndicator'
import { QuickAddTask } from '@/features/tasks/QuickAddTask'
import { TaskList } from '@/features/tasks/TaskList'
import { useTasks } from '@/features/tasks/useTasks'
import { addDays, todayIn } from '@/lib/dates'

const dateOptions: Intl.DateTimeFormatOptions = { weekday: 'long', month: 'long', day: 'numeric' }

function formatToday(locale: string | undefined, timezone: string | undefined): string {
  try {
    const options = timezone ? { ...dateOptions, timeZone: timezone } : dateOptions
    return new Intl.DateTimeFormat(locale, options).format(new Date())
  } catch {
    return new Intl.DateTimeFormat(undefined, dateOptions).format(new Date())
  }
}

const linkClass =
  'inline-flex items-center gap-1 rounded-md text-xs font-medium text-muted transition-colors hover:text-accent focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none'

function Panel({
  id,
  icon: Icon,
  title,
  to,
  linkLabel,
  children,
}: {
  id: string
  icon: LucideIcon
  title: string
  to: string
  linkLabel: string
  children: ReactNode
}) {
  return (
    <section aria-labelledby={id}>
      <Card className="p-5">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Icon className="size-4 shrink-0 text-subtle" aria-hidden />
            <h2 id={id} className="text-sm font-medium text-foreground">
              {title}
            </h2>
          </div>
          <Link to={to} className={linkClass}>
            {linkLabel}
            <ArrowRight className="size-3.5" aria-hidden />
          </Link>
        </div>
        {children}
      </Card>
    </section>
  )
}

function quiet(message: string) {
  return <p className="py-3 text-sm text-subtle">{message}</p>
}

export function OverviewPage() {
  const { data } = useCurrentUser()
  const displayName = data?.user.display_name
  const locale = data?.settings.locale
  const timezone = data?.settings.timezone
  const today = todayIn(timezone)

  const focusParams = { open: true, due_to: today, limit: 8 }
  const upcomingParams = {
    open: true,
    due_from: addDays(today, 1),
    due_to: addDays(today, 7),
    limit: 6,
  }
  const focus = useTasks(focusParams)

  const due = focus.data?.total
  const summary =
    due === undefined
      ? 'Here is where things stand.'
      : due === 0
        ? 'Nothing is due today. A good day to get ahead.'
        : `${due} ${due === 1 ? 'task needs' : 'tasks need'} your attention today.`

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1.5">
          <time dateTime={today} className="block font-mono text-xs text-subtle capitalize">
            {formatToday(locale, timezone)}
          </time>
          <h1 className="text-2xl font-medium tracking-tight text-foreground sm:text-3xl">
            Welcome back{displayName ? `, ${displayName}` : ''}
          </h1>
          <p className="text-sm text-muted">{summary}</p>
        </div>
        <StatusIndicator />
      </header>

      <nav aria-label="Quick actions" className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Link to="/assistant/new" className={buttonVariants({ size: 'lg' })}>
          <MessageSquare className="size-4" aria-hidden />
          New chat
        </Link>
        <Link to="/tasks?new=1" className={buttonVariants({ size: 'lg', variant: 'secondary' })}>
          <Plus className="size-4" aria-hidden />
          Add task
        </Link>
      </nav>

      <div className="grid items-start gap-6 lg:grid-cols-2">
        <Panel
          id="focus-heading"
          icon={ListTodo}
          title="Today"
          to="/tasks?view=today"
          linkLabel="All tasks"
        >
          <QuickAddTask
            defaults={{ due_date: today }}
            placeholder="Add a task for today and press Enter"
            className="mb-2"
          />
          <TaskList
            params={focusParams}
            label="Due today or overdue"
            empty={
              <EmptyState
                icon={Sunrise}
                title="You are clear for today"
                description="Overdue tasks and tasks due today appear here."
                className="py-4"
              />
            }
          />
        </Panel>

        <Panel
          id="upcoming-heading"
          icon={CalendarClock}
          title="Next 7 days"
          to="/tasks?view=upcoming"
          linkLabel="Upcoming"
        >
          <TaskList
            params={upcomingParams}
            label="Due in the next 7 days"
            empty={quiet('Nothing scheduled for the coming week.')}
          />
        </Panel>
      </div>

      <p className="flex items-center gap-2 text-xs text-subtle">
        <CalendarCheck className="size-3.5" aria-hidden />
        Press{' '}
        <kbd className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-muted">
          Ctrl K
        </kbd>{' '}
        anywhere to search or create
      </p>
    </div>
  )
}
