import { useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { Select } from '@/components/ui/Select'

import type { MailStatus } from './api'
import { useImportEmail } from './useMail'

function lastImport({ import_count: count, import_capped: capped }: MailStatus) {
  if (count === null) return null
  const added = count === 0 ? 'No older email was missing.' : `Older email imported: ${count}.`
  return capped ? `${added} There is more: import again to bring it.` : added
}

/** Asks for the email from before the mailbox was connected. It arrives in the background. */
export function ImportEmail({ status }: { status: MailStatus }) {
  const [open, setOpen] = useState(false)
  const [days, setDays] = useState('7')
  const ask = useImportEmail()
  const last = lastImport(status)
  const close = () => setOpen(false)
  const start = () => {
    ask.reset()
    setOpen(true)
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    ask.mutate(Number(days), { onSuccess: close })
  }
  return (
    <>
      <span role="status" className="text-xs text-subtle">
        {status.importing
          ? `Importing older email… ${status.import_count ?? 0} so far.`
          : ask.isSuccess && last}
      </span>
      {!status.importing && (
        <Button variant="secondary" size="sm" onClick={start}>
          Import older email
        </Button>
      )}
      <Dialog
        open={open}
        onClose={close}
        title="Import older email"
        description="Brings what was already in your inbox, up to 500 emails at a time. Your mailbox does not change."
      >
        <form onSubmit={submit} className="flex flex-col gap-4 text-sm">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="import-days" className="font-medium text-foreground">
              Received in
            </label>
            <Select
              id="import-days"
              data-autofocus
              value={days}
              onChange={(event) => setDays(event.target.value)}
            >
              <option value="7">The last 7 days</option>
              <option value="30">The last 30 days</option>
            </Select>
          </div>
          <p className="text-xs leading-relaxed text-subtle">
            No model reads the ones more than 2 days old, so they have no category or summary,
            unless you ask for a draft. Their text is erased after 30 days, like the rest.
          </p>
          {last && <p className="text-xs text-subtle">Last time: {last}</p>}
          {ask.isError && (
            <p role="alert" className="text-danger">
              {ask.error.message}
            </p>
          )}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button variant="ghost" onClick={close}>
              Cancel
            </Button>
            <Button type="submit" disabled={ask.isPending}>
              {ask.isPending ? 'Asking…' : 'Import'}
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  )
}
