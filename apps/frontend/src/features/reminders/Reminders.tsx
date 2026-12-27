import { useState, type FormEvent } from 'react'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { Trash2 } from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { useCurrentUser } from '@/features/auth/useAuth'
import { formatDateTime } from '@/lib/dates'

import { REMINDER_MAX_LENGTH } from './api'
import { useCreateReminder, useDeleteReminder, useReminders } from './useReminders'

/** Write one and delete those still to come. */
export function Reminders() {
  const { data: auth } = useCurrentUser()
  const { data, isPending } = useReminders()
  const create = useCreateReminder()
  const remove = useDeleteReminder()
  const [text, setText] = useState('')
  const [at, setAt] = useState('')

  const submit = (event: FormEvent) => {
    event.preventDefault()
    create.mutate(
      { text: text.trim(), at },
      {
        onSuccess: () => {
          setText('')
          setAt('')
        },
      },
    )
  }

  return (
    <div className="flex flex-col gap-3">
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <Input
          aria-label="Reminder"
          placeholder="Remind me to…"
          required
          pattern=".*\S.*"
          maxLength={REMINDER_MAX_LENGTH}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <Input
          type="datetime-local"
          aria-label="Day and time"
          required
          value={at}
          onChange={(event) => setAt(event.target.value)}
          className="min-w-0 flex-1"
        />
        <Button
          type="submit"
          variant="secondary"
          disabled={create.isPending || !text.trim() || !at}
        >
          {create.isPending ? 'Adding…' : 'Add'}
        </Button>
      </form>
      {create.isError && (
        <p role="alert" className="text-sm text-danger">
          {create.error instanceof ApiError && create.error.code === 'reminder_in_past'
            ? 'That time has already passed.'
            : 'The reminder could not be added. Try again.'}
        </p>
      )}
      {!data ? (
        <p role={isPending ? 'status' : 'alert'} className="py-1 text-sm text-subtle">
          {isPending ? 'Loading reminders…' : 'Your reminders could not be loaded.'}
        </p>
      ) : data.items.length === 0 ? (
        <p className="py-1 text-sm text-subtle">No reminders to come.</p>
      ) : (
        <ul aria-label="Reminders to come" className="flex flex-col">
          {data.items.map((reminder) => (
            <li key={reminder.id} className="flex items-start gap-3 py-1.5 text-sm">
              <div className="min-w-0 flex-1">
                <p className="break-words text-foreground">{reminder.text}</p>
                <time dateTime={reminder.remind_at} className="text-xs text-subtle">
                  {formatDateTime(
                    reminder.remind_at,
                    auth?.settings.locale,
                    auth?.settings.timezone,
                  )}
                </time>
              </div>
              <button
                type="button"
                aria-label={`Delete reminder: ${reminder.text}`}
                title="Delete"
                disabled={remove.isPending}
                onClick={() => remove.mutate(reminder.id)}
                className="grid size-9 shrink-0 place-items-center rounded-lg text-subtle transition-colors hover:bg-white/5 hover:text-danger focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none disabled:opacity-40"
              >
                <Trash2 className="size-4" aria-hidden />
              </button>
            </li>
          ))}
        </ul>
      )}
      {remove.isError && (
        <p role="alert" className="text-sm text-danger">
          The reminder could not be deleted. Try again.
        </p>
      )}
    </div>
  )
}
