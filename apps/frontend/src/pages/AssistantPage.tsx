import { Fragment, useEffect, useRef, useState, type FocusEvent, type FormEvent } from 'react'
import { Link, NavLink, useLocation, useNavigate, useParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { Button, buttonVariants } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  MessageSquarePlus,
  Pencil,
  Trash2,
} from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { formatEur, unavailableReasonText } from '@/features/ai/api'
import { ModelPicker } from '@/features/ai/ModelPicker'
import { useAiSettings, useAiUsage, useUpdateAiSettings } from '@/features/ai/useAi'
import { useCurrentUser } from '@/features/auth/useAuth'
import { ActionCards } from '@/features/chat/ActionCards'
import type { Conversation } from '@/features/chat/api'
import { Composer } from '@/features/chat/Composer'
import { canRecord } from '@/features/chat/microphone'
import { MessageBubble } from '@/features/chat/MessageBubble'
import { TalkPanel } from '@/features/chat/TalkPanel'
import { SaveToMemoryButton } from '@/features/memory/SaveToMemoryButton'
import {
  useActions,
  useApprovals,
  useChat,
  useConversations,
  useCreateConversation,
  useDeleteConversation,
  useMessages,
  useRenameConversation,
} from '@/features/chat/useChat'
import { useTalk } from '@/features/chat/useTalk'
import { restoreDraft } from '@/lib/drafts'
import { cn } from '@/lib/utils'

const iconButton =
  'grid size-8 shrink-0 place-items-center rounded-md text-subtle transition-colors hover:bg-white/5 hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none'

const draftKey = (conversationId: string | undefined) => `chat:${conversationId ?? 'new'}`

export function AssistantPage() {
  // `/assistant` lists conversations (on small screens), `/assistant/new` starts one.
  const { conversationId: routeId } = useParams()
  const conversationId = routeId === 'new' ? undefined : routeId
  const navigate = useNavigate()
  const { data: auth } = useCurrentUser()
  const conversations = useConversations()
  const messages = useMessages(conversationId)
  const settings = useAiSettings()
  const usage = useAiUsage()
  const switchModel = useUpdateAiSettings()
  const create = useCreateConversation()
  const rename = useRenameConversation()
  const remove = useDeleteConversation()
  const chat = useChat()
  const wantsToTalk = (useLocation().state as { talk?: true } | null)?.talk
  const [dialog, setDialog] = useState<'rename' | 'delete' | null>(null)

  const current = conversations.data?.find((c) => c.id === conversationId)
  const streamingHere = chat.conversationId === conversationId && conversationId !== undefined
  const busyElsewhere = chat.isStreaming && !streamingHere
  const error = streamingHere ? chat.error : null
  const provider = settings.data?.providers.find((p) => p.id === settings.data.provider)
  const model = provider?.models.find((m) => m.id === settings.data?.model)
  const budget = usage.data
  const locale = auth?.settings.locale

  // Same order as the server: an unverified model first, then a provider without a key.
  // The stored selection is never replaced; the user chooses another model.
  const disabledReason = !settings.data
    ? undefined
    : model && model.unavailable_reason === 'metadata_unverified'
      ? `Your selected model, ${model.id}, is not available: ${unavailableReasonText(model.unavailable_reason)}. Choose another model`
      : provider && !provider.configured
        ? `${provider.label} has no API key on the server`
        : budget?.blocked
          ? 'Monthly AI budget reached'
          : undefined

  // Keep the newest content in view while a reply streams in.
  const scrollerRef = useRef<HTMLDivElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const messageCount = messages.data?.length ?? 0
  // A card can arrive without a new word; it must be in view too.
  const cardCount =
    (useApprovals(conversationId).data?.length ?? 0) +
    (useActions(conversationId).data?.length ?? 0)
  useEffect(() => {
    const scroller = scrollerRef.current
    if (scroller) scroller.scrollTop = scroller.scrollHeight
  }, [messageCount, cardCount, chat.text, chat.pending, conversationId])

  // IntersectionObserver fallback for the jump-to-bottom button when CSS scroll-state queries are unavailable.
  useEffect(() => {
    const scroller = scrollerRef.current
    const sentinel = endRef.current
    if (!scroller || !sentinel) return
    if (window.CSS?.supports?.('container-type', 'scroll-state')) return
    if (typeof IntersectionObserver === 'undefined') return

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          scroller.classList.toggle('is-away-from-bottom', !entry.isIntersecting)
        }
      },
      { root: scroller, threshold: 0.1 },
    )
    observer.observe(sentinel)
    return () => {
      observer.disconnect()
      scroller.classList.remove('is-away-from-bottom')
    }
  }, [conversationId, messageCount])

  const scrollToBottom = () => {
    const scroller = scrollerRef.current
    scroller?.scrollTo({ top: scroller.scrollHeight, behavior: 'smooth' })
  }

  const handleJumpBlur = (event: FocusEvent<HTMLButtonElement>) => {
    // If the floating button hides while focused (e.g. keyboard scroll back to bottom),
    // keep focus inside the scroll region instead of dropping it to <body>.
    if (!event.relatedTarget) {
      scrollerRef.current?.focus({ preventScroll: true })
    }
  }

  // A conversation created here is still the same one; any other ends the talk.
  const talking = useRef(conversationId)
  const send = async (
    content: string,
    options?: Parameters<typeof chat.send>[2],
  ): Promise<boolean> => {
    let id = conversationId
    if (!id) {
      try {
        id = (await create.mutateAsync()).id
      } catch {
        if (!options) restoreDraft(draftKey(undefined), content)
        return false
      }
      talking.current = id
      void navigate(`/assistant/${id}`, { replace: true })
    }
    const sent = await chat.send(id, content, options)
    // In the conversation it was for: the owner may be in another page by now.
    if (!sent && !options) restoreDraft(draftKey(id), content)
    return sent
  }

  const dictationSeconds =
    settings.data?.dictation_enabled && settings.data.dictation_available
      ? settings.data.limits.max_dictation_seconds
      : undefined
  const talk = useTalk(dictationSeconds ?? 0, {
    ask: (text, onText) => send(text, { spoken: true, onText }),
    cancel: chat.stop,
  })
  const startTalk = talk.start
  const canTalk = dictationSeconds !== undefined && canRecord() && !disabledReason
  useEffect(() => {
    // From the button of the home page. Only once: going back here must not listen again.
    if (!wantsToTalk || !canTalk) return
    void navigate('.', { replace: true, state: null })
    startTalk()
  }, [wantsToTalk, canTalk, navigate, startTalk])
  const endTalk = talk.end
  useEffect(() => {
    if (talking.current !== conversationId) endTalk()
    talking.current = conversationId
  }, [conversationId, endTalk])

  const notFound =
    conversationId !== undefined &&
    messages.error instanceof ApiError &&
    messages.error.status === 404
  const lastWarning = budget && !budget.blocked ? budget.reached.at(-1) : undefined

  return (
    <div className="grid h-[calc(100dvh-6.5rem)] min-h-[26rem] lg:grid-cols-[15rem_minmax(0,1fr)]">
      <div
        className={cn(
          'flex min-h-0 flex-col overflow-hidden lg:border-r lg:border-border lg:pr-4',
          routeId && 'hidden lg:flex',
        )}
      >
        <div className="pb-3">
          <Link
            to="/assistant/new"
            className={cn(buttonVariants({ variant: 'secondary' }), 'w-full')}
          >
            <MessageSquarePlus className="size-4" aria-hidden />
            New conversation
          </Link>
        </div>
        <nav aria-label="Conversations" className="min-h-0 flex-1 overflow-y-auto pb-2">
          {conversations.isPending ? (
            <p role="status" className="px-2 py-3 text-sm text-subtle">
              Loading conversations…
            </p>
          ) : conversations.isError ? (
            <div role="alert" className="space-y-2 px-2 py-3 text-sm text-muted">
              <p>Conversations could not be loaded.</p>
              <Button variant="secondary" size="sm" onClick={() => void conversations.refetch()}>
                Retry
              </Button>
            </div>
          ) : conversations.data.length === 0 ? (
            <p className="px-2 py-3 text-sm text-subtle">
              No conversations yet. Ask something to start one.
            </p>
          ) : (
            <ul className="space-y-0.5">
              {conversations.data.map((conversation) => (
                <li key={conversation.id}>
                  <NavLink
                    to={`/assistant/${conversation.id}`}
                    className={({ isActive }) =>
                      cn(
                        'block truncate rounded-lg px-3 py-2 text-sm transition-colors focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none',
                        isActive
                          ? 'bg-elevated font-medium text-foreground'
                          : 'text-muted hover:bg-surface hover:text-foreground',
                      )
                    }
                  >
                    {conversation.title}
                  </NavLink>
                </li>
              ))}
            </ul>
          )}
        </nav>
        {budget && (
          <Link
            to="/settings"
            className="rounded-lg px-3 py-2 text-xs text-subtle transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none focus-visible:ring-inset"
          >
            This month:{' '}
            <span className="tabular-nums">
              {formatEur(budget.spent_eur, locale)} of {formatEur(budget.budget_eur, locale)}
            </span>
          </Link>
        )}
      </div>

      <div
        className={cn(
          'min-h-0 min-w-0 flex-col overflow-hidden lg:pl-4',
          routeId ? 'flex' : 'hidden lg:flex',
        )}
      >
        <header className="flex items-center gap-2 border-b border-border pb-2.5 lg:px-2">
          {routeId && (
            <Link
              to="/assistant"
              aria-label="All conversations"
              className={cn(iconButton, 'lg:hidden')}
            >
              <ArrowLeft className="size-4" aria-hidden />
            </Link>
          )}
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-sm font-semibold text-foreground">
              {current?.title ?? (conversationId ? 'Conversation' : 'New conversation')}
            </h1>
          </div>
          {current && (
            <>
              <button
                type="button"
                aria-label="Rename conversation"
                title="Rename"
                className={iconButton}
                onClick={() => {
                  rename.reset()
                  setDialog('rename')
                }}
              >
                <Pencil className="size-4" aria-hidden />
              </button>
              <button
                type="button"
                aria-label="Delete conversation"
                title="Delete"
                className={iconButton}
                onClick={() => {
                  remove.reset()
                  setDialog('delete')
                }}
              >
                <Trash2 className="size-4" aria-hidden />
              </button>
            </>
          )}
        </header>

        <div
          ref={scrollerRef}
          tabIndex={-1}
          className="chat-scroller min-h-0 flex-1 overflow-y-auto px-1 py-5 outline-none lg:px-2"
        >
          {notFound ? (
            <p className="text-sm text-muted">
              This conversation does not exist or was deleted.{' '}
              <Link to="/assistant/new" className="text-accent underline underline-offset-2">
                Start a new one
              </Link>
              .
            </p>
          ) : conversationId && messages.isPending ? (
            <p role="status" className="text-sm text-subtle">
              Loading messages…
            </p>
          ) : conversationId && messages.isError ? (
            <div role="alert" className="space-y-2 text-sm text-muted">
              <p>Messages could not be loaded.</p>
              <Button variant="secondary" size="sm" onClick={() => void messages.refetch()}>
                Retry
              </Button>
            </div>
          ) : messageCount === 0 && !chat.pending && !(streamingHere && chat.isStreaming) ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
              <h2 className="text-xl font-semibold tracking-tight text-foreground">
                How can I help?
              </h2>
              <p className="max-w-sm text-sm leading-relaxed text-muted">
                Ask a question or have it change your tasks. Every change appears here with Undo,
                and it asks you before deleting anything.
              </p>
            </div>
          ) : (
            <ul aria-label="Messages" className="mx-auto flex max-w-3xl flex-col gap-3 pb-4">
              {messages.data?.map((message, index) => (
                <Fragment key={message.id}>
                  <MessageBubble
                    role={message.role}
                    content={message.content}
                    status={message.status}
                    cards={
                      message.role === 'assistant' && (
                        <ActionCards conversationId={conversationId} messageId={message.id} />
                      )
                    }
                    actions={message.content && <SaveToMemoryButton content={message.content} />}
                  />
                  <ActionCards
                    conversationId={conversationId}
                    messageId={null}
                    from={index === 0 ? undefined : message.created_at}
                    until={messages.data[index + 1]?.created_at}
                  />
                </Fragment>
              ))}
              {streamingHere && chat.pending && (
                <MessageBubble role="user" content={chat.pending} />
              )}
              {streamingHere && chat.isStreaming && (
                <MessageBubble role="assistant" content={chat.text} streaming />
              )}
            </ul>
          )}
          <div ref={endRef} aria-hidden className="h-px w-px" />
          {messageCount > 0 && (
            <div className="jump-to-bottom-wrap">
              <button
                type="button"
                onClick={scrollToBottom}
                onBlur={handleJumpBlur}
                aria-label="Jump to latest messages"
                className="jump-to-bottom inline-flex border border-border bg-elevated shadow-lg shadow-black/40 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:text-accent focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
              >
                <ArrowDown className="size-3.5" aria-hidden />
                Latest
              </button>
            </div>
          )}
        </div>

        {create.isError && !conversationId && (
          <p role="alert" className="mb-1 text-sm text-danger">
            The conversation could not be started. Try again.
          </p>
        )}
        {error && (
          <div
            role="alert"
            className="mb-1 flex flex-wrap items-center gap-3 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger"
          >
            <AlertTriangle className="size-4 shrink-0" aria-hidden />
            <span className="min-w-0 flex-1">{error.message}</span>
            {error.canRetry && conversationId && (
              <Button
                variant="secondary"
                size="sm"
                disabled={switchModel.isPending || chat.isStreaming}
                onClick={() => void chat.send(conversationId, null)}
              >
                Retry
              </Button>
            )}
            {(error.code === 'budget_exceeded' ||
              error.code === 'model_not_verified' ||
              error.code === 'output_limit') && (
              <Link to="/settings" className={buttonVariants({ variant: 'secondary', size: 'sm' })}>
                Open settings
              </Link>
            )}
          </div>
        )}
        {busyElsewhere && (
          <p role="status" className="mb-1 text-sm text-muted">
            It is still answering in{' '}
            <Link to={`/assistant/${chat.conversationId}`} className="underline underline-offset-2">
              another conversation
            </Link>
            . You can send this when it ends.
          </p>
        )}
        {!error && disabledReason && (
          <p role="status" className="mb-1 text-sm text-warning">
            {disabledReason}.{' '}
            <Link to="/settings" className="underline underline-offset-2">
              Open settings
            </Link>
          </p>
        )}
        {!error && !disabledReason && lastWarning !== undefined && budget && (
          <p role="status" className="mb-1 text-xs text-warning">
            {Math.round(budget.percent)}% of this month's AI budget is used (
            {formatEur(budget.remaining_eur, locale)} left).
          </p>
        )}

        {switchModel.isError && (
          <p role="alert" className="mb-1 text-sm text-danger">
            The {switchModel.variables.model ? 'model' : 'effort'} could not be changed. Try again.
          </p>
        )}

        {talk.error && (
          <p role="alert" className="mb-1 text-sm text-danger">
            {talk.error}
          </p>
        )}
        {talk.phase && <TalkPanel phase={talk.phase} noVoice={talk.noVoice} onEnd={talk.end} />}
        <div className={cn(talk.phase && 'hidden')}>
          <Composer
            key={conversationId ?? 'new'}
            draftKey={draftKey(conversationId)}
            onSend={(content) => void send(content)}
            onStop={chat.stop}
            isStreaming={streamingHere && chat.isStreaming}
            busyElsewhere={busyElsewhere}
            // A message must not leave with the previous choice while the change is being saved.
            disabledReason={switchModel.isPending ? 'Saving your choice…' : disabledReason}
            autoFocus
            dictationSeconds={dictationSeconds}
            onTalk={talk.start}
          >
            <ModelPicker
              settings={settings.data}
              disabled={switchModel.isPending || chat.isStreaming}
              onChange={(changes) => switchModel.mutate(changes)}
            />
          </Composer>
        </div>
      </div>

      <RenameDialog
        open={dialog === 'rename' && current !== undefined}
        conversation={current}
        isPending={rename.isPending}
        failed={rename.isError}
        onClose={() => setDialog(null)}
        onSubmit={(title) =>
          current && rename.mutate({ id: current.id, title }, { onSuccess: () => setDialog(null) })
        }
      />

      <Dialog
        open={dialog === 'delete' && current !== undefined}
        onClose={() => setDialog(null)}
        role="alertdialog"
        title="Delete this conversation?"
        description={`“${current?.title ?? ''}” and its messages will be permanently deleted. The usage it consumed stays in this month's total.`}
      >
        {remove.isError && (
          <p role="alert" className="mb-4 text-sm text-danger">
            The conversation could not be deleted. Try again.
          </p>
        )}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            data-autofocus
            onClick={() => setDialog(null)}
            className={buttonVariants({ variant: 'ghost' })}
          >
            Cancel
          </button>
          <Button
            variant="danger"
            disabled={remove.isPending}
            onClick={() =>
              current &&
              remove.mutate(current.id, {
                onSuccess: () => {
                  setDialog(null)
                  void navigate('/assistant', { replace: true })
                },
              })
            }
          >
            {remove.isPending ? 'Deleting…' : 'Delete conversation'}
          </Button>
        </div>
      </Dialog>
    </div>
  )
}

function RenameDialog({
  open,
  conversation,
  isPending,
  failed,
  onClose,
  onSubmit,
}: {
  open: boolean
  conversation: Conversation | undefined
  isPending: boolean
  failed: boolean
  onClose: () => void
  onSubmit: (title: string) => void
}) {
  return (
    <Dialog open={open} onClose={onClose} title="Rename conversation">
      <RenameForm
        key={conversation?.id}
        initial={conversation?.title ?? ''}
        isPending={isPending}
        failed={failed}
        onClose={onClose}
        onSubmit={onSubmit}
      />
    </Dialog>
  )
}

function RenameForm({
  initial,
  isPending,
  failed,
  onClose,
  onSubmit,
}: {
  initial: string
  isPending: boolean
  failed: boolean
  onClose: () => void
  onSubmit: (title: string) => void
}) {
  const [title, setTitle] = useState(initial)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (title.trim()) onSubmit(title.trim())
  }
  return (
    <form onSubmit={submit} className="flex flex-col gap-5">
      <div className="flex flex-col gap-1.5">
        <label htmlFor="conversation-title" className="text-sm font-medium text-foreground">
          Title
        </label>
        <Input
          id="conversation-title"
          data-autofocus
          maxLength={200}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
      </div>
      {failed && (
        <p role="alert" className="text-sm text-danger">
          The conversation could not be renamed. Try again.
        </p>
      )}
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={isPending || !title.trim()}>
          {isPending ? 'Saving…' : 'Save'}
        </Button>
      </div>
    </form>
  )
}
