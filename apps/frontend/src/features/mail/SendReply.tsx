import { Button, buttonVariants } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { useCurrentUser } from '@/features/auth/useAuth'
import { formatDateTime } from '@/lib/dates'

import { formatSize, isLeaving, type EmailDetail, type Reply } from './api'
import { useApproveReply, usePreviewReply } from './useMail'

const NOT_SENT: Record<NonNullable<Reply['error']>, string> = {
  auth: 'Not sent: your mail server rejected the user name or the password.',
  connection: 'Not sent: your mail server could not be reached.',
  rejected: 'Not sent: your mail server refused it.',
  expired: 'Not sent: the mail service did not do it within 15 minutes. Check that it is running.',
  files: 'Not sent: the attached files are no longer here. Attach them again.',
}

function outcome({ status, error }: Reply): { text: string; className: string } {
  if (status === 'sent') return { text: 'Sent.', className: 'text-success' }
  if (status === 'failed') {
    return { text: error ? NOT_SENT[error] : 'Not sent.', className: 'text-danger' }
  }
  if (status === 'review') {
    return {
      text: 'It may or may not have been sent. Look in the Sent folder of your mailbox, or ask them, before you send it again.',
      className: 'text-warning',
    }
  }
  return {
    text: status === 'approved' ? 'Waiting to be sent…' : 'Sending…',
    className: 'text-muted',
  }
}

function FileList({ files }: Pick<Reply, 'files'>) {
  return (
    <ul>
      {files.map(({ name, size }, index) => (
        <li key={index}>
          {name} <span className="text-xs text-subtle">({formatSize(size)})</span>
        </li>
      ))}
    </ul>
  )
}

/** Shows exactly what would leave; only approving that sends it. */
export function SendReply({ email, disabled }: { email: EmailDetail; disabled: boolean }) {
  const preview = usePreviewReply(email.id)
  const approve = useApproveReply(email.id)
  const seen = preview.data
  const error = preview.error ?? approve.error
  const elsewhere = seen && seen.recipient.toLowerCase() !== email.from_address.toLowerCase()
  const review = () => {
    approve.reset()
    preview.mutate()
  }
  return (
    <>
      <Button
        variant={disabled ? 'secondary' : 'primary'}
        disabled={disabled || preview.isPending || approve.isPending}
        onClick={review}
      >
        Review and send
      </Button>
      {error && (
        <p role="alert" className="w-full text-sm text-danger">
          {error.message}
        </p>
      )}
      <Dialog
        open={seen !== undefined}
        onClose={preview.reset}
        title="Send this reply?"
        description="This is all that will be sent. It cannot be undone."
      >
        {seen && (
          <div className="flex flex-col gap-4 text-sm">
            {email.replies[0]?.status === 'review' && (
              <p className="text-warning">
                An earlier reply may already have been sent. This would be a second one.
              </p>
            )}
            {elsewhere && (
              <p className="text-warning">
                It goes to an address that is not the sender’s ({email.from_address || 'unknown'}).
                Check that you trust it.
              </p>
            )}
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
              <dt className="text-subtle">From</dt>
              <dd className="break-words text-foreground">{seen.sender}</dd>
              <dt className="text-subtle">To</dt>
              <dd className="font-medium break-words text-foreground">{seen.recipient}</dd>
              <dt className="text-subtle">Subject</dt>
              <dd className="break-words text-foreground">{seen.subject}</dd>
              {seen.files.length > 0 && (
                <>
                  <dt className="text-subtle">Files</dt>
                  <dd className="break-words text-foreground">
                    <FileList files={seen.files} />
                  </dd>
                </>
              )}
            </dl>
            <div
              role="region"
              aria-label="Text"
              tabIndex={0}
              className="max-h-72 overflow-y-auto rounded-lg border border-border bg-surface p-3 break-words whitespace-pre-wrap text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
            >
              {seen.text}
            </div>
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                data-autofocus
                onClick={preview.reset}
                className={buttonVariants({ variant: 'ghost' })}
              >
                Cancel
              </button>
              <Button
                disabled={approve.isPending}
                onClick={() => approve.mutate(seen.args_hash, { onSettled: preview.reset })}
              >
                {approve.isPending ? 'Approving…' : 'Approve and send'}
              </Button>
            </div>
          </div>
        )}
      </Dialog>
    </>
  )
}

/** The replies already approved and how each one ended. */
export function ReplyHistory({ replies }: { replies: Reply[] }) {
  const { data: auth } = useCurrentUser()
  if (replies.length === 0) return null
  return (
    <ul aria-label="Your replies" className="space-y-2" aria-live="polite">
      {replies.map((reply) => {
        const { text, className } = outcome(reply)
        return (
          <li key={reply.id} className="rounded-lg border border-border bg-surface p-3 text-sm">
            <p className={className}>{text}</p>
            <p className="mt-0.5 text-xs break-words text-subtle">
              To {reply.recipient} ·{' '}
              <time dateTime={reply.updated_at}>
                {formatDateTime(reply.updated_at, auth?.settings.locale, auth?.settings.timezone)}
              </time>
            </p>
            {reply.files.length > 0 && (
              <div className="mt-1 text-xs break-words text-muted">
                <FileList files={reply.files} />
              </div>
            )}
            {!isLeaving(reply) && reply.text !== null && (
              <details className="mt-1.5">
                <summary className="cursor-pointer text-xs text-muted hover:text-foreground">
                  Show text
                </summary>
                <p className="mt-1.5 break-words whitespace-pre-wrap text-foreground">
                  {reply.text}
                </p>
              </details>
            )}
          </li>
        )
      })}
    </ul>
  )
}
