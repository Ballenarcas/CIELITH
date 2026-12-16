import { Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'

import { cn } from '@/lib/utils'

import { useCreateTask } from './useTasks'

interface QuickAddTaskProps {
  /** Applied to every task created here (e.g. "due today"). */
  defaults?: { due_date?: string }
  placeholder?: string | undefined
  className?: string
}

/** One-line capture: type a title, press Enter, keep typing the next one. */
export function QuickAddTask({
  defaults,
  placeholder = 'Add a task and press Enter',
  className,
}: QuickAddTaskProps) {
  const [title, setTitle] = useState('')
  const create = useCreateTask()

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const trimmed = title.trim()
    if (!trimmed || create.isPending) return
    create.mutate({ ...defaults, title: trimmed }, { onSuccess: () => setTitle('') })
  }

  return (
    <form onSubmit={submit} className={className}>
      <div
        className={cn(
          'flex items-center gap-3 rounded-lg border border-dashed border-border px-3 transition-colors focus-within:border-accent/60 focus-within:bg-background/60 hover:border-subtle/60',
          create.isError && 'border-danger/60',
        )}
      >
        <Plus className="size-4 shrink-0 text-subtle" aria-hidden />
        <input
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          maxLength={200}
          aria-label="New task title"
          placeholder={placeholder}
          enterKeyHint="done"
          className="h-10 min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-subtle"
        />
        {title.trim() && (
          <button
            type="submit"
            disabled={create.isPending}
            className="rounded-md px-2 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/10 focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none disabled:opacity-50"
          >
            {create.isPending ? 'Adding…' : 'Add'}
          </button>
        )}
      </div>
      {create.isError && (
        <p role="alert" className="mt-1.5 text-xs text-danger">
          The task could not be added. Try again.
        </p>
      )}
    </form>
  )
}
