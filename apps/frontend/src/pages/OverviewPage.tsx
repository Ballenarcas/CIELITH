import type { ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { Button, buttonVariants } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { ArrowRight, MessageSquare, Soundwave, Sunrise } from '@/components/ui/icons'
import { useAiSettings } from '@/features/ai/useAi'
import { AlsoToday } from '@/features/briefing/AlsoToday'
import { useCurrentUser } from '@/features/auth/useAuth'
import { canRecord } from '@/features/chat/microphone'
import { StatusIndicator } from '@/features/health/StatusIndicator'
import { Reminders } from '@/features/reminders/Reminders'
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
  title,
  to,
  linkLabel,
  children,
}: {
  id: string
  title: string
  to?: string
  linkLabel?: string
  children: ReactNode
}) {
  return (
    <section aria-labelledby={id}>
      <div className="mb-3 flex items-center justify-between gap-3 border-b border-border pb-2">
        <h2 id={id} className="text-base font-medium text-foreground">
          {title}
        </h2>
        {to && (
          <Link to={to} className={linkClass}>
            {linkLabel}
            <ArrowRight className="size-3.5" aria-hidden />
          </Link>
        )}
      </div>
      {children}
    </section>
  )
}

function quiet(message: string) {
  return <p className="py-3 text-sm text-subtle">{message}</p>
}

export function OverviewPage() {
  const { data } = useCurrentUser()
  const { data: ai } = useAiSettings()
  const navigate = useNavigate()
  const canTalk = ai?.dictation_enabled && ai.dictation_available && canRecord()
  const displayName = data?.user.display_name
  const locale = data?.settings.locale
  const timezone = data?.settings.timezone
  const today = todayIn(timezone)

  const focusParams = { open: true, due_to: today, or_in_progress: true, limit: 8 }
  const upcomingParams = {
    status: 'todo' as const, // those in progress are already in Today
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
        ? 'Nothing is due or in progress. A good day to get ahead.'
        : `${due} ${due === 1 ? 'task needs' : 'tasks need'} your attention today.`

  return (
    <div className="flex flex-col gap-8">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <time dateTime={today} className="block text-sm text-subtle first-letter:uppercase">
            {formatToday(locale, timezone)}
          </time>
          <h1 className="text-2xl font-semibold tracking-tight text-foreground">
            Welcome back{displayName ? `, ${displayName}` : ''}
          </h1>
          <p className="text-sm text-muted">{summary}</p>
          <StatusIndicator />
        </div>
        <div className="flex gap-2">
          {canTalk && (
            <Button
              variant="secondary"
              onClick={() => void navigate('/assistant/new', { state: { talk: true } })}
            >
              <Soundwave className="size-4" aria-hidden />
              Talk
            </Button>
          )}
          <Link to="/assistant/new" className={buttonVariants()}>
            <MessageSquare className="size-4" aria-hidden />
            New chat
          </Link>
        </div>
      </header>

      {/* One column per block on a wide screen; two when nothing else is on today. */}
      <div className="grid items-start gap-10 lg:grid-cols-2 lg:gap-12 2xl:auto-cols-fr 2xl:grid-flow-col 2xl:grid-cols-none">
        <Panel id="focus-heading" title="Today" to="/tasks?view=today" linkLabel="All tasks">
          <QuickAddTask
            defaults={{ due_date: today }}
            placeholder="Add a task for today and press Enter"
            className="mb-2"
          />
          <TaskList
            params={focusParams}
            label="Due today, overdue or in progress"
            empty={
              <EmptyState
                icon={Sunrise}
                title="You are clear for today"
                description="Overdue tasks, those due today and those in progress appear here."
                className="py-4"
              />
            }
          />
        </Panel>

        <div className="flex flex-col gap-10 2xl:contents">
          <AlsoToday />
          <div className="flex flex-col gap-10">
            <Panel
              id="upcoming-heading"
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
            <Panel id="reminders-heading" title="Reminders">
              <Reminders />
            </Panel>
          </div>
        </div>
      </div>
    </div>
  )
}
