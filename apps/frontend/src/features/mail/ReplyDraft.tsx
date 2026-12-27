import { useState, type FormEvent } from 'react'
import { Link, useBeforeUnload, useBlocker } from 'react-router-dom'

import { Button, buttonVariants } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { Dialog } from '@/components/ui/Dialog'
import { Textarea } from '@/components/ui/Textarea'
import { useAiSettings } from '@/features/ai/useAi'
import { useDraft } from '@/lib/drafts'

import { DraftFiles } from './DraftFiles'
import { DRAFT_MAX, INSTRUCTIONS_MAX, isLeaving, type EmailDetail } from './api'
import { ReplyHistory, SendReply } from './SendReply'
import { useAddFiles, useAskForDraft, useDeleteDraft, useRemoveFile, useSaveDraft } from './useMail'

// Each of them loses text the owner may have written.
const CONFIRM = {
  replace: {
    title: 'Replace your draft?',
    loses: 'Once the new one is ready, this text is lost.',
    action: 'Replace draft',
  },
  delete: {
    title: 'Delete this draft?',
    loses: 'Its text and any attached files will be lost. This cannot be undone.',
    action: 'Delete draft',
  },
  leave: {
    title: 'Leave without saving?',
    loses: 'What you changed since the last save will be lost.',
    action: 'Leave',
  },
} as const

export function ReplyDraft({ email }: { email: EmailDetail }) {
  const { data: ai, isPending: loadingAi } = useAiSettings()
  const ask = useAskForDraft(email.id)
  const save = useSaveDraft(email.id)
  const remove = useDeleteDraft(email.id)
  const addFiles = useAddFiles(email.id)
  const removeFile = useRemoveFile(email.id)
  const changes = [ask, save, remove, addFiles, removeFile]
  const [instructions, setInstructions] = useState('')
  const [edited, setEdited] = useDraft(`mail:${email.id}`) // null: as it is saved
  const [byHand, setByHand] = useState(false)
  const [confirming, setConfirming] = useState<'replace' | 'delete' | null>(null)

  const saved = email.draft?.text ?? ''
  const text = edited ?? saved
  const unsaved = edited !== null && edited.trim() !== saved
  const busy = changes.some((change) => change.isPending) || isLeaving(email.replies[0])
  const error = changes.find((change) => change.error)?.error
  // Without a model that reads email there are no drafts, even if one to write is still chosen.
  const writer = ai && ai.background_provider && (ai.writer_provider ?? ai.background_provider)
  const provider = ai?.providers.find((p) => p.id === writer)?.label
  const canAsk = email.text !== null && provider !== undefined
  // An empty box is only in the way while a model can write the draft.
  const showDraft =
    byHand ||
    edited !== null ||
    email.draft !== null ||
    email.files.length > 0 ||
    (!loadingAi && !canAsk)

  const blocker = useBlocker(
    // Searching in the list next to it changes the address, not the email.
    ({ currentLocation, nextLocation }) =>
      unsaved && currentLocation.pathname !== nextLocation.pathname,
  )
  useBeforeUnload((event) => {
    if (unsaved) event.preventDefault()
  })

  const clearErrors = () => changes.forEach((change) => change.reset())
  const write = () => {
    clearErrors()
    ask.mutate(instructions.trim(), { onSuccess: () => setEdited(null) })
  }
  const submitAsk = (event: FormEvent) => {
    event.preventDefault()
    if (text.trim()) setConfirming('replace')
    else write()
  }
  const submitSave = (event: FormEvent) => {
    event.preventDefault()
    clearErrors()
    save.mutate(text, { onSuccess: () => setEdited(null) })
  }

  const question = blocker.state === 'blocked' ? 'leave' : confirming
  const cancel = () => {
    setConfirming(null)
    blocker.reset?.()
  }
  const confirm = () => {
    setConfirming(null)
    if (question === 'leave') {
      setEdited(null)
      blocker.proceed?.()
    } else if (question === 'replace') write()
    else {
      clearErrors()
      remove.mutate(undefined, { onSuccess: () => setEdited(null) })
    }
  }

  return (
    <section aria-labelledby="reply-heading" className="space-y-2">
      <h2 id="reply-heading" className="text-base font-medium text-foreground">
        Your reply
      </h2>
      <p className="text-xs text-subtle">
        {email.can_send
          ? 'Nothing is sent until you approve exactly what will leave.'
          : 'Only a draft: sending is not set up for this mailbox. Copy it there to answer.'}
      </p>
      <ReplyHistory replies={email.replies} />
      <Card className="flex flex-col gap-5 p-4 sm:p-5">
        {email.text === null ? null : provider ? (
          <form onSubmit={submitAsk} className="flex flex-col gap-2">
            <label htmlFor="draft-instructions" className="text-sm text-foreground">
              What should it say?
            </label>
            <Textarea
              id="draft-instructions"
              aria-describedby="draft-sent"
              placeholder="Say yes, but ask to move it to Friday"
              className="min-h-16"
              maxLength={INSTRUCTIONS_MAX}
              value={instructions}
              disabled={busy}
              onChange={(e) => setInstructions(e.target.value)}
            />
            <p id="draft-sent" className="text-xs text-subtle">
              This email, your name and what you write here are sent to {provider}. Your tasks and
              memories are not.
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" variant={showDraft ? 'secondary' : 'primary'} disabled={busy}>
                {ask.isPending ? 'Writing…' : text.trim() ? 'Write it again' : 'Write a draft'}
              </Button>
              {!showDraft && (
                <>
                  <Button variant="ghost" disabled={busy} onClick={() => setByHand(true)}>
                    Write it yourself
                  </Button>
                  <span role="status" className="text-xs text-subtle">
                    {ask.isPending && 'This can take a minute.'}
                  </span>
                </>
              )}
            </div>
          </form>
        ) : (
          ai && (
            <p className="text-sm text-subtle">
              To have a model write it,{' '}
              <Link to="/settings" className="text-accent underline-offset-4 hover:underline">
                choose the one for email in Settings
              </Link>
              .
            </p>
          )
        )}

        {showDraft && (
          <form onSubmit={submitSave} className="flex flex-col gap-2">
            <label htmlFor="draft-text" className="text-sm text-foreground">
              Draft
            </label>
            {email.draft?.proposed && !unsaved && (
              <p className="text-xs text-muted">
                CIELITH wrote this before you asked. Read it before you approve it.
              </p>
            )}
            <Textarea
              id="draft-text"
              autoFocus={byHand}
              className="min-h-40"
              maxLength={DRAFT_MAX}
              value={text}
              disabled={busy}
              onChange={(e) => setEdited(e.target.value)}
            />
            <DraftFiles
              files={email.files}
              canAdd={email.can_send}
              adding={addFiles.isPending}
              disabled={busy}
              onAdd={(chosen) => {
                clearErrors()
                const present = email.files.reduce((total, file) => total + file.size, 0)
                addFiles.mutate({ present, chosen })
              }}
              onRemove={(id) => {
                clearErrors()
                removeFile.mutate(id)
              }}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="submit"
                // Once saved, the next step is to review it.
                variant={email.can_send && email.draft && !unsaved ? 'secondary' : 'primary'}
                disabled={busy || !unsaved || !text.trim()}
              >
                {save.isPending ? 'Saving…' : 'Save draft'}
              </Button>
              {email.can_send && email.draft && (
                <SendReply email={email} disabled={busy || unsaved} />
              )}
              {email.draft && (
                <Button variant="ghost" disabled={busy} onClick={() => setConfirming('delete')}>
                  {remove.isPending ? 'Deleting…' : 'Delete draft'}
                </Button>
              )}
              <span role="status" className="text-xs text-subtle">
                {ask.isPending
                  ? 'This can take a minute.'
                  : unsaved
                    ? 'Not saved'
                    : email.draft && 'Saved'}
              </span>
            </div>
          </form>
        )}
        {error && (
          <p role="alert" className="text-sm text-danger">
            {error.message}
          </p>
        )}
      </Card>

      <Dialog
        open={question !== null}
        onClose={cancel}
        role="alertdialog"
        title={CONFIRM[question ?? 'leave'].title}
        description={CONFIRM[question ?? 'leave'].loses}
      >
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            data-autofocus
            onClick={cancel}
            className={buttonVariants({ variant: 'ghost' })}
          >
            Cancel
          </button>
          <Button variant="danger" onClick={confirm}>
            {CONFIRM[question ?? 'leave'].action}
          </Button>
        </div>
      </Dialog>
    </section>
  )
}
