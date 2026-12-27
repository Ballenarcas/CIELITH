import { useEffect } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { EmptyState } from '@/components/ui/EmptyState'
import { AlertTriangle, ArrowLeft, Mail, Paperclip, Search, SearchX } from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { PageHeader } from '@/components/ui/PageHeader'
import { useAiSettings } from '@/features/ai/useAi'
import { useCurrentUser } from '@/features/auth/useAuth'
import { ImportEmail } from '@/features/mail/ImportEmail'
import { ReplyDraft } from '@/features/mail/ReplyDraft'
import type { Email, EmailDetail, EmailListParams, MailStatus } from '@/features/mail/api'
import { useEmail, useEmails, useMailStatus } from '@/features/mail/useMail'
import { formatDateTime } from '@/lib/dates'
import { useDebounced } from '@/lib/useDebounced'
import { cn } from '@/lib/utils'

// Everything is the default view: a sender that deceives the sorting must not hide its email.
const VIEWS = [
  { id: 'all', label: 'All', params: {}, empty: 'No email yet' },
  {
    id: 'reply',
    label: 'Needs a reply',
    params: { category: 'reply' },
    empty: 'Nothing needs a reply',
  },
  { id: 'people', label: 'Not bulk', params: { bulk: 'false' }, empty: 'No email yet' },
] as const satisfies { id: string; label: string; params: EmailListParams; empty: string }[]

const CATEGORY = {
  reply: { label: 'Needs a reply', variant: 'accent' },
  info: { label: 'Information', variant: 'default' },
  noise: { label: 'Noise', variant: 'default' },
  unsure: { label: 'Not sure', variant: 'warning' },
} as const

export function MailPage() {
  const { emailId } = useParams()
  return (
    <div className={cn(emailId && 'items-start gap-10 xl:grid xl:grid-cols-[22rem_minmax(0,1fr)]')}>
      <EmailList openId={emailId} />
      {emailId && <EmailView key={emailId} id={emailId} />}
    </div>
  )
}

function useDateTime() {
  const { data: auth } = useCurrentUser()
  return (iso: string) => formatDateTime(iso, auth?.settings.locale, auth?.settings.timezone)
}

function Badges({ email }: { email: Email }) {
  const category = email.category && CATEGORY[email.category]
  if (!category && !email.bulk) return null
  return (
    <span className="flex flex-wrap gap-1.5">
      {category && <Badge variant={category.variant}>{category.label}</Badge>}
      {email.urgent && <Badge variant="warning">Urgent</Badge>}
      {email.bulk && <Badge>Bulk</Badge>}
    </span>
  )
}

/** The page of all email or, on a wide screen, the column next to the open one. */
function EmailList({ openId }: { openId: string | undefined }) {
  const [params, setParams] = useSearchParams()
  const view = VIEWS.find((v) => v.id === params.get('view')) ?? VIEWS[0]
  const q = params.get('q') ?? ''
  const search = useDebounced(q.trim())
  const status = useMailStatus()
  const emails = useEmails({ ...view.params, q: search })
  const dateTime = useDateTime()

  const update = (key: string, value: string | undefined) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }

  if (status.data?.set_up === false) {
    if (openId) return <div />
    return (
      <div className="flex flex-col gap-6">
        <PageHeader title="Email" />
        <Card className="p-6 sm:p-8">
          <EmptyState
            icon={Mail}
            title="No mailbox yet"
            description="CIELITH can read one inbox, without changing it. Set the MAIL_ variables on the server: the steps are in docs/development/DEVELOPMENT_SETUP.md."
          />
        </Card>
      </div>
    )
  }

  return (
    <div
      className={cn(
        'flex flex-col gap-6',
        openId &&
          'hidden xl:sticky xl:top-14 xl:-my-6 xl:flex xl:h-[calc(100dvh-3.5rem)] xl:overflow-y-auto xl:py-6 xl:pr-3',
      )}
    >
      {!openId && (
        <PageHeader
          title="Email"
          description="Categories and summaries come from a model and can be wrong."
          actions={
            status.data && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2 sm:justify-end">
                <LastRead status={status.data} />
                <ImportEmail status={status.data} />
              </div>
            )
          }
        />
      )}
      {!openId && status.data && <Problems status={status.data} />}

      <div
        className={cn(
          'flex flex-col gap-3',
          !openId && 'lg:flex-row lg:items-center lg:justify-between',
        )}
      >
        <div
          role="group"
          aria-label="Email view"
          className="flex shrink-0 gap-1 overflow-x-auto rounded-lg border border-border bg-surface p-1"
        >
          {VIEWS.map(({ id, label }) => (
            <button
              key={id}
              type="button"
              aria-pressed={view.id === id}
              onClick={() => update('view', id === 'all' ? undefined : id)}
              className={cn(
                'h-8 flex-1 rounded-md px-3 text-xs font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none lg:flex-none',
                view.id === id ? 'bg-elevated text-foreground' : 'text-muted hover:text-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>
        <div className={cn('relative w-full', !openId && 'sm:w-64')}>
          <Search
            aria-hidden
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle"
          />
          <Input
            type="search"
            aria-label="Search email"
            placeholder="Search by sender or subject"
            maxLength={200}
            value={q}
            onChange={(e) => update('q', e.target.value)}
            className="pl-9"
          />
        </div>
      </div>

      {emails.isPending ? (
        <p role="status" className="text-sm text-subtle">
          Loading email…
        </p>
      ) : !emails.data ? (
        <Card className="p-6">
          <EmptyState
            icon={AlertTriangle}
            title="Email could not be loaded"
            description="Check your connection and try again."
            action={
              <Button variant="secondary" size="sm" onClick={() => void emails.refetch()}>
                Retry
              </Button>
            }
          />
        </Card>
      ) : emails.data.length === 0 ? (
        <Card className="p-6 sm:p-8">
          {search ? (
            <EmptyState
              icon={SearchX}
              title="No matching email"
              description="Only senders and subjects are searched."
              action={
                <Button variant="secondary" size="sm" onClick={() => update('q', undefined)}>
                  Clear search
                </Button>
              }
            />
          ) : (
            <EmptyState
              icon={Mail}
              title={view.empty}
              description="Email that arrives from now on will show up here. You can also import older email."
            />
          )}
        </Card>
      ) : (
        <>
          <ul aria-label="Email" className="divide-y divide-border border-y border-border">
            {emails.data.map((email) => (
              <li key={email.id}>
                <Link
                  to={{ pathname: `/mail/${email.id}`, search: params.toString() }}
                  aria-current={email.id === openId ? 'page' : undefined}
                  className="flex flex-col gap-1 px-2 py-3.5 transition-colors hover:bg-surface focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none focus-visible:ring-inset aria-[current=page]:bg-elevated"
                >
                  <span className="flex flex-col gap-x-4 gap-y-0.5 sm:flex-row sm:items-baseline sm:justify-between">
                    <span className="min-w-0 truncate text-xs text-muted">
                      {email.from_name && `${email.from_name} · `}
                      {email.from_address || 'Unknown sender'}
                    </span>
                    <time dateTime={email.received_at} className="shrink-0 text-xs text-subtle">
                      {dateTime(email.received_at)}
                    </time>
                  </span>
                  <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="line-clamp-2 min-w-0 text-sm font-medium break-words text-foreground">
                      {email.subject || '(no subject)'}
                    </span>
                    <Badges email={email} />
                  </span>
                  {email.summary && (
                    <span
                      className={cn('text-sm break-words text-muted', openId && 'line-clamp-2')}
                    >
                      {email.summary}
                    </span>
                  )}
                </Link>
              </li>
            ))}
          </ul>
          {emails.isFetchNextPageError && (
            <p role="alert" className="text-sm text-danger">
              Older email could not be loaded. Try again.
            </p>
          )}
          {emails.hasNextPage && (
            <Button
              variant="secondary"
              className="self-center"
              disabled={emails.isFetchingNextPage}
              onClick={() => void emails.fetchNextPage()}
            >
              {emails.isFetchingNextPage ? 'Loading…' : 'Show older'}
            </Button>
          )}
        </>
      )}
    </div>
  )
}

function useLastRead(status: MailStatus) {
  const dateTime = useDateTime()
  return status.checked_at
    ? `Last read ${dateTime(status.checked_at)}.`
    : 'It has not been read yet.'
}

function LastRead({ status }: { status: MailStatus }) {
  const last = useLastRead(status)
  return status.last_error === null && !status.stopped ? (
    <p className="text-xs text-subtle">{last}</p>
  ) : null
}

const NOT_SORTED: Record<NonNullable<MailStatus['sorting_error']>, string> = {
  budget: 'the daily or the monthly limit is used up. It goes on when there is money again.',
  model: 'the model you chose cannot be used.',
  key: 'its provider rejected the API key. Check it on the server.',
  provider: 'its provider does not answer. It is tried again every few minutes.',
}

/** What stops email from arriving or from being sorted; nothing when all is well. */
function Problems({ status }: { status: MailStatus }) {
  const last = useLastRead(status)
  const { data: ai } = useAiSettings()
  const unsorted = ai?.background_model === null
  const { last_error, stopped, sorting_error } = status
  if (last_error === null && !stopped && !sorting_error && !unsorted) return null
  return (
    <div className="space-y-1 text-sm">
      {status.last_error !== null && (
        <p role="alert" className="text-warning">
          {status.last_error === 'auth'
            ? 'Your mail server rejected the user name or the password. Check the MAIL_ variables on the server.'
            : 'Your mail server could not be reached. It will be tried again.'}{' '}
          {last}
        </p>
      )}
      {status.stopped && (
        <p role="alert" className="text-warning">
          {status.checked_at ? 'New email is not arriving.' : 'Your email is not being read.'} The
          mail process on the server is not running or is stuck: check the “mail” container. {last}
        </p>
      )}
      {sorting_error && !unsorted && (
        <p role="alert" className="text-warning">
          New email is not being sorted, so nobody tells you if one needs a reply:{' '}
          {NOT_SORTED[sorting_error]}{' '}
          <Link to="/settings" className="underline underline-offset-4">
            Open settings
          </Link>
        </p>
      )}
      {unsorted && (
        <p className="text-subtle">
          No model sorts your email.{' '}
          <Link to="/settings" className="text-accent underline-offset-4 hover:underline">
            Choose one in Settings
          </Link>
        </p>
      )}
    </div>
  )
}

function EmailView({ id }: { id: string }) {
  const { search } = useLocation()
  const email = useEmail(id)
  // The list stays when another email opens, so the browser would keep the place in the page.
  useEffect(() => {
    document.documentElement.scrollTop = 0
  }, [])
  const missing = email.error instanceof ApiError && email.error.status === 404
  return (
    <div className="flex flex-col gap-6">
      <Link
        to={{ pathname: '/mail', search }}
        className="inline-flex items-center gap-1.5 self-start rounded text-sm text-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
      >
        <ArrowLeft className="size-4" aria-hidden />
        All email
      </Link>
      {email.data ? (
        <EmailContent email={email.data} />
      ) : email.isPending ? (
        <p role="status" className="text-sm text-subtle">
          Loading email…
        </p>
      ) : (
        <Card className="p-6">
          <EmptyState
            icon={AlertTriangle}
            title={missing ? 'Email not found' : 'The email could not be loaded'}
            description={
              missing ? 'It may have been removed.' : 'Check your connection and try again.'
            }
            action={
              missing ? undefined : (
                <Button variant="secondary" size="sm" onClick={() => void email.refetch()}>
                  Retry
                </Button>
              )
            }
          />
        </Card>
      )}
    </div>
  )
}

function EmailContent({ email }: { email: EmailDetail }) {
  const dateTime = useDateTime()
  const elsewhere =
    email.reply_to !== null && email.reply_to.toLowerCase() !== email.from_address.toLowerCase()
  return (
    <article className="grid items-start gap-x-10 gap-y-6 max-3xl:max-w-3xl 3xl:grid-cols-2">
      <header className="space-y-2 3xl:col-span-2">
        <h1 className="text-2xl font-semibold tracking-tight break-words text-foreground">
          {email.subject || '(no subject)'}
        </h1>
        <p className="text-sm break-words text-muted">
          {email.from_name && `${email.from_name} · `}
          {email.from_address || 'Unknown sender'}
        </p>
        {elsewhere && (
          <p className="text-sm break-words text-warning">
            Replies would go to another address: {email.reply_to}
          </p>
        )}
        <time dateTime={email.received_at} className="block text-xs text-subtle">
          {dateTime(email.received_at)}
        </time>
        <Badges email={email} />
      </header>

      <div className="flex min-w-0 flex-col gap-6">
        {email.summary && (
          <div>
            <p className="text-xs text-subtle">Summary by a model. It can be wrong.</p>
            <p className="mt-1 text-sm break-words text-muted">{email.summary}</p>
          </div>
        )}

        <Card className="p-4 sm:p-5">
          {email.text === null ? (
            <p className="text-sm text-subtle">
              The text is erased 30 days after it arrives. The email is still in your mailbox.
            </p>
          ) : (
            // Plain text on purpose: no images, no links to click, nothing that runs.
            <p className="text-sm leading-relaxed break-words whitespace-pre-wrap text-foreground">
              {email.text || 'This email has no text.'}
            </p>
          )}
          {email.truncated && (
            <p className="mt-4 border-t border-border/70 pt-3 text-xs text-subtle">
              This email is longer than what is shown. Read the rest in your mailbox.
            </p>
          )}
        </Card>

        {email.attachments.length > 0 && (
          <section aria-labelledby="files-heading" className="space-y-2">
            <h2 id="files-heading" className="text-sm font-medium text-foreground">
              Attached files
            </h2>
            <p className="text-xs text-subtle">Not downloaded. Open them in your mailbox.</p>
            <ul className="space-y-1">
              {email.attachments.map((name, index) => (
                <li key={index} className="flex items-start gap-2 text-sm text-muted">
                  <Paperclip className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                  <span className="min-w-0 break-words">{name}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      <ReplyDraft email={email} />
    </article>
  )
}
