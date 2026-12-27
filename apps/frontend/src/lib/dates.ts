/** Calendar-day helpers. Days are `YYYY-MM-DD` strings, which sort and compare correctly. */

/** Today's date in the given IANA time zone (the browser's zone if omitted or invalid). */
export function todayIn(timeZone?: string, now: Date = new Date()): string {
  const format = (zone?: string) =>
    new Intl.DateTimeFormat('en-CA', {
      ...(zone ? { timeZone: zone } : {}),
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(now)
  try {
    return format(timeZone)
  } catch {
    return format()
  }
}

export function addDays(day: string, amount: number): string {
  const date = new Date(`${day}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() + amount)
  return date.toISOString().slice(0, 10)
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000)
}

export interface DueInfo {
  label: string
  tone: 'overdue' | 'today' | 'soon' | 'later'
}

/** Human label for a due day relative to today: "Today", "Tomorrow", "Fri", "12 Nov"… */
export function describeDue(day: string, today: string, locale?: string): DueInfo {
  const delta = daysBetween(today, day)
  const date = new Date(`${day}T00:00:00Z`)
  const format = (options: Intl.DateTimeFormatOptions) => {
    try {
      return new Intl.DateTimeFormat(locale, { ...options, timeZone: 'UTC' }).format(date)
    } catch {
      return new Intl.DateTimeFormat(undefined, { ...options, timeZone: 'UTC' }).format(date)
    }
  }
  const short = format(
    day.slice(0, 4) === today.slice(0, 4)
      ? { day: 'numeric', month: 'short' }
      : { day: 'numeric', month: 'short', year: 'numeric' },
  )
  if (delta < 0) return { label: short, tone: 'overdue' }
  if (delta === 0) return { label: 'Today', tone: 'today' }
  if (delta === 1) return { label: 'Tomorrow', tone: 'soon' }
  if (delta < 7) {
    // Some locales (es, fr…) write weekdays in lower case; as a standalone label it is capitalised.
    const weekday = format({ weekday: 'long' })
    return { label: weekday.charAt(0).toUpperCase() + weekday.slice(1), tone: 'soon' }
  }
  return { label: short, tone: 'later' }
}

const dateTime: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeStyle: 'short' }

/** Format an ISO timestamp in the user's locale and time zone, falling back to the browser's. */
export function formatDateTime(iso: string, locale?: string, timeZone?: string): string {
  const date = new Date(iso)
  try {
    return new Intl.DateTimeFormat(locale, timeZone ? { ...dateTime, timeZone } : dateTime).format(
      date,
    )
  } catch {
    return new Intl.DateTimeFormat(undefined, dateTime).format(date)
  }
}

/** A calendar day (YYYY-MM-DD) in the user's locale, or as it is if it is not one. */
export function formatDay(day: string, locale?: string): string {
  const date = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(date.getTime())) return day
  const options: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeZone: 'UTC' }
  try {
    return new Intl.DateTimeFormat(locale, options).format(date)
  } catch {
    return new Intl.DateTimeFormat(undefined, options).format(date)
  }
}
