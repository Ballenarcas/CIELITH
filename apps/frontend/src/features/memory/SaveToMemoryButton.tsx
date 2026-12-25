import { Brain, Check } from '@/components/ui/icons'

import { MEMORY_CONTENT_MAX } from './api'
import { useCreateMemory } from './useMemories'

/** Saves a chat message as a pinned memory. Only ever runs on the user's click. */
export function SaveToMemoryButton({ content }: { content: string }) {
  const create = useCreateMemory()
  const text = content.trim()
  const tooLong = text.length > MEMORY_CONTENT_MAX

  if (create.isSuccess) {
    return (
      <span role="status" className="inline-flex items-center gap-1 text-xs text-subtle">
        <Check className="size-3.5" aria-hidden />
        Saved to memory
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-2">
      <button
        type="button"
        disabled={!text || tooLong || create.isPending}
        title={
          tooLong ? `Too long for a memory (${MEMORY_CONTENT_MAX} characters at most)` : undefined
        }
        onClick={() => create.mutate({ content: text })}
        className="inline-flex items-center gap-1 rounded text-xs text-subtle hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
      >
        <Brain className="size-3.5" aria-hidden />
        {create.isPending ? 'Saving…' : 'Save to memory'}
      </button>
      {create.isError && (
        <span role="alert" className="text-xs text-danger">
          Could not save. Try again.
        </span>
      )}
    </span>
  )
}
