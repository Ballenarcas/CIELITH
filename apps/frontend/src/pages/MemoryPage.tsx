import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'

import { Button, buttonVariants } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { Dialog } from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { AlertTriangle, Brain, Search, SearchX } from '@/components/ui/icons'
import { Input } from '@/components/ui/Input'
import { PageHeader } from '@/components/ui/PageHeader'
import { Textarea } from '@/components/ui/Textarea'
import { MEMORY_CONTENT_MAX, type Memory } from '@/features/memory/api'
import {
  useCreateMemory,
  useDeleteMemory,
  useMemories,
  useUpdateMemory,
} from '@/features/memory/useMemories'
import { useDebounced } from '@/lib/useDebounced'
import { cn } from '@/lib/utils'

export function MemoryPage() {
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const search = useDebounced(q.trim())
  const memories = useMemories({ q: search || undefined, limit: 100 })
  const setQuery = (value: string) => setParams(value ? { q: value } : {}, { replace: true })
  const data = memories.data

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Memory"
        description="Pinned memories are sent with every message; the others, only when they share words with yours. The assistant can save and edit them too, and you can undo it from the chat."
      />

      <div className="grid items-start gap-6 xl:grid-cols-[24rem_minmax(0,1fr)] xl:gap-12">
        <NewMemoryForm />

        <div className="flex min-w-0 flex-col gap-6">
          {(q || (data && data.total > 0)) && (
            <div className="relative w-full sm:max-w-xs">
              <Search
                aria-hidden
                className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle"
              />
              <Input
                type="search"
                aria-label="Search memories"
                placeholder="Search memories"
                maxLength={200}
                value={q}
                onChange={(e) => setQuery(e.target.value)}
                className="pl-9"
              />
            </div>
          )}

          {memories.isPending ? (
            <p role="status" className="text-sm text-subtle">
              Loading memories…
            </p>
          ) : memories.isError && !data ? (
            <Card className="p-6">
              <EmptyState
                icon={AlertTriangle}
                title="Memories could not be loaded"
                description="Check your connection and try again."
                action={
                  <Button variant="secondary" size="sm" onClick={() => void memories.refetch()}>
                    Retry
                  </Button>
                }
              />
            </Card>
          ) : data && data.items.length === 0 ? (
            <Card className="p-6 sm:p-8">
              {search ? (
                <EmptyState
                  icon={SearchX}
                  title="No matching memories"
                  description="Nothing you saved matches that search."
                  action={
                    <Button variant="secondary" size="sm" onClick={() => setQuery('')}>
                      Clear search
                    </Button>
                  }
                />
              ) : (
                <EmptyState
                  icon={Brain}
                  title="No memories yet"
                  description="Add facts and preferences the assistant should keep in mind, or save a chat message with “Save to memory”."
                />
              )}
            </Card>
          ) : data ? (
            <>
              <ul
                aria-label="Memories"
                className={cn(
                  'divide-y divide-border border-y border-border',
                  memories.isPlaceholderData && 'opacity-60',
                )}
              >
                {data.items.map((memory) => (
                  <MemoryItem key={memory.id} memory={memory} />
                ))}
              </ul>
              {data.total > data.items.length && (
                <p className="text-xs text-subtle">
                  Showing {data.items.length} of {data.total}. Use search to narrow the list.
                </p>
              )}
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function NewMemoryForm() {
  const create = useCreateMemory()
  const [content, setContent] = useState('')
  const [pinned, setPinned] = useState(true)

  const submit = (event: FormEvent) => {
    event.preventDefault()
    create.mutate(
      { content: content.trim(), pinned },
      {
        onSuccess: () => {
          setContent('')
          setPinned(true)
        },
      },
    )
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <Textarea
        className="min-h-16 xl:min-h-32"
        aria-label="New memory"
        placeholder="Something the assistant should remember, e.g. “I work mornings and prefer answers in Spanish.”"
        maxLength={MEMORY_CONTENT_MAX}
        value={content}
        onChange={(e) => setContent(e.target.value)}
      />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm text-foreground">
          <input
            type="checkbox"
            checked={pinned}
            onChange={(e) => setPinned(e.target.checked)}
            className="size-4 accent-[var(--color-accent)]"
          />
          Always send
        </label>
        <Button type="submit" disabled={!content.trim() || create.isPending}>
          {create.isPending ? 'Saving…' : 'Save memory'}
        </Button>
      </div>
      {create.isError && (
        <p role="alert" className="text-sm text-danger">
          The memory could not be saved. Try again.
        </p>
      )}
    </form>
  )
}

function MemoryItem({ memory }: { memory: Memory }) {
  const update = useUpdateMemory()
  const remove = useDeleteMemory()
  const [editing, setEditing] = useState<string | null>(null)
  const [confirmingDelete, setConfirmingDelete] = useState(false)

  const save = (event: FormEvent) => {
    event.preventDefault()
    update.mutate(
      { id: memory.id, changes: { content: (editing ?? '').trim() } },
      { onSuccess: () => setEditing(null) },
    )
  }

  return (
    <li>
      <div className="flex flex-col gap-1 px-2 py-3">
        {editing === null ? (
          <p className="text-sm leading-relaxed break-words whitespace-pre-wrap text-foreground">
            {memory.content}
          </p>
        ) : (
          <form onSubmit={save} className="flex flex-col gap-2">
            <Textarea
              aria-label="Edit memory"
              maxLength={MEMORY_CONTENT_MAX}
              value={editing}
              onChange={(e) => setEditing(e.target.value)}
            />
            <div className="flex gap-2">
              <Button type="submit" size="sm" disabled={!editing.trim() || update.isPending}>
                Save
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setEditing(null)}>
                Cancel
              </Button>
            </div>
          </form>
        )}
        <div className="flex flex-wrap items-center gap-2 text-xs text-subtle">
          <span>{memory.pinned ? 'Always sent' : 'Sent when related'}</span>
          <span className="ml-auto flex gap-1">
            <Button
              variant="ghost"
              size="sm"
              aria-pressed={memory.pinned}
              disabled={update.isPending}
              onClick={() => update.mutate({ id: memory.id, changes: { pinned: !memory.pinned } })}
            >
              {memory.pinned ? 'Unpin' : 'Pin'}
            </Button>
            {editing === null && (
              <Button variant="ghost" size="sm" onClick={() => setEditing(memory.content)}>
                Edit
              </Button>
            )}
            <Button variant="ghost" size="sm" onClick={() => setConfirmingDelete(true)}>
              Delete
            </Button>
          </span>
        </div>
        {update.isError && (
          <p role="alert" className="text-sm text-danger">
            The memory could not be updated. Try again.
          </p>
        )}
      </div>

      <Dialog
        open={confirmingDelete}
        onClose={() => setConfirmingDelete(false)}
        role="alertdialog"
        title="Delete this memory?"
        description="The assistant will no longer know it. This cannot be undone."
      >
        {remove.isError && (
          <p role="alert" className="mb-4 text-sm text-danger">
            The memory could not be deleted. Try again.
          </p>
        )}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            data-autofocus
            onClick={() => setConfirmingDelete(false)}
            className={buttonVariants({ variant: 'ghost' })}
          >
            Cancel
          </button>
          <Button
            variant="danger"
            disabled={remove.isPending}
            onClick={() =>
              remove.mutate(memory.id, { onSuccess: () => setConfirmingDelete(false) })
            }
          >
            {remove.isPending ? 'Deleting…' : 'Delete memory'}
          </Button>
        </div>
      </Dialog>
    </li>
  )
}
