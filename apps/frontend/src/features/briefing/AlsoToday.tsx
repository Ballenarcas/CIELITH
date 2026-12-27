import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { Bell, CalendarDays, Mail } from '@/components/ui/icons'
import { BRIEFING_KEY } from '@/features/reminders/useReminders'

import { fetchBriefing } from './api'

const ICONS = {
  event: { Icon: CalendarDays, label: 'Event' },
  reminder: { Icon: Bell, label: 'Reminder' },
}

/** The calendar, the reminders and the email of today. Nothing if there is none. */
export function AlsoToday() {
  const { data, isError } = useQuery({
    queryKey: BRIEFING_KEY,
    queryFn: fetchBriefing,
    staleTime: 5 * 60_000, // each time, the server downloads the calendar
  })
  const note = isError
    ? 'Your calendar, reminders and email could not be loaded.'
    : data?.calendar_failed
      ? 'Your calendar could not be read.'
      : data?.calendar_incomplete
        ? 'Some repeating events of your calendar are not understood and may be missing.'
        : null
  if (!note && !data?.items.length && !data?.emails) return null

  return (
    <section aria-labelledby="also-heading">
      <h2
        id="also-heading"
        className="mb-3 border-b border-border pb-2 text-base font-medium text-foreground"
      >
        Also today
      </h2>
      <ul className="flex flex-col gap-3 text-sm text-foreground">
        {data?.items.map(({ kind, time, text }, index) => {
          const { Icon, label } = ICONS[kind]
          return (
            <li key={index} className="flex items-start gap-3">
              <Icon className="mt-0.5 size-4 shrink-0 text-subtle" aria-label={label} />
              <span className="w-14 shrink-0 text-muted tabular-nums">{time ?? 'All day'}</span>
              <span className="min-w-0 break-words">{text}</span>
            </li>
          )
        })}
        {data !== undefined && data.emails > 0 && (
          <li className="flex items-start gap-3">
            <Mail className="mt-0.5 size-4 shrink-0 text-subtle" aria-hidden />
            <Link to="/mail" className="rounded-md hover:text-accent">
              {data.emails === 1
                ? '1 new email needs a reply'
                : `${data.emails} new emails need a reply`}
            </Link>
          </li>
        )}
      </ul>
      {note && <p className="mt-3 text-xs text-subtle">{note}</p>}
    </section>
  )
}
