import { useState } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { Bell } from '@/components/ui/icons'
import { useCurrentUser } from '@/features/auth/useAuth'
import { formatDateTime } from '@/lib/dates'

import {
  useMarkAllNotificationsRead,
  useMarkNotificationsRead,
  useNotifications,
  usePush,
} from './useNotifications'

export function NotificationBell() {
  const [open, setOpen] = useState(false)
  const { data: auth } = useCurrentUser()
  const { data, isError } = useNotifications()
  const markRead = useMarkNotificationsRead()
  const markAllRead = useMarkAllNotificationsRead()
  usePush() // here because the bell is on every page
  const items = data?.items ?? []
  const unread = data?.unread ?? 0
  // The unread ones come first, and the newest of them before the rest.
  const newest = items.find((item) => item.read_at === null)?.created_at

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={unread > 0 ? `Notifications, ${unread} unread` : 'Notifications'}
        aria-haspopup="dialog"
        className="relative grid size-9 shrink-0 place-items-center rounded-lg text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
      >
        <Bell className="size-4" aria-hidden />
        {unread > 0 && (
          <span
            aria-hidden
            className="absolute top-0 right-0 grid h-4 min-w-4 place-items-center rounded-full bg-accent px-1 text-[10px] font-semibold text-background"
          >
            {unread > 9 ? '9+' : unread}
          </span>
        )}
      </button>
      {/* Announced when a notice arrives while the user is doing something else. */}
      <span role="status" className="sr-only">
        {unread > 0 ? `Unread notifications: ${unread}` : ''}
      </span>

      <Dialog open={open} onClose={() => setOpen(false)} title="Notifications">
        {isError && (
          <p role="alert" className="mb-4 text-sm text-danger">
            Notifications could not be updated.
          </p>
        )}
        {data && items.length === 0 && (
          <p className="text-sm text-muted">Nothing yet. Reminders will appear here.</p>
        )}
        <ul className="flex flex-col gap-4">
          {items.map((item) => (
            <li key={item.id} className="flex gap-3 text-sm">
              <span
                aria-hidden
                className={`mt-1.5 size-2 shrink-0 rounded-full ${item.read_at ? '' : 'bg-accent'}`}
              />
              <div className="min-w-0">
                <p className={`break-words ${item.read_at ? 'text-muted' : 'text-foreground'}`}>
                  {item.read_at === null && <span className="sr-only">Unread: </span>}
                  {item.link ? (
                    <Link
                      to={item.link}
                      onClick={() => {
                        setOpen(false)
                        if (item.read_at === null) markRead.mutate([item.id])
                      }}
                      className="rounded underline-offset-4 hover:text-accent hover:underline focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
                    >
                      {item.text}
                    </Link>
                  ) : (
                    item.text
                  )}
                </p>
                <time dateTime={item.created_at} className="text-xs text-subtle">
                  {formatDateTime(item.created_at, auth?.settings.locale, auth?.settings.timezone)}
                </time>
              </div>
            </li>
          ))}
        </ul>
        {newest !== undefined && (
          <div className="mt-5 border-t border-border/70 pt-4">
            <Button
              variant="secondary"
              disabled={markAllRead.isPending}
              onClick={() => markAllRead.mutate(newest)}
            >
              Mark all as read
            </Button>
            {markAllRead.isError && (
              <p role="alert" className="mt-2 text-sm text-danger">
                Could not mark them as read.
              </p>
            )}
          </div>
        )}
      </Dialog>
    </>
  )
}
