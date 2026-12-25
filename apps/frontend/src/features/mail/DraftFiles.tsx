import { useRef } from 'react'

import { Button } from '@/components/ui/Button'
import { Paperclip, X } from '@/components/ui/icons'

import { FILES_MAX_BYTES, formatSize, type DraftFile } from './api'

/** The files that will go with the reply. Each one is saved as soon as it is added. */
export function DraftFiles({
  files,
  canAdd,
  adding,
  disabled,
  onAdd,
  onRemove,
}: {
  files: DraftFile[]
  canAdd: boolean
  adding: boolean
  disabled: boolean
  onAdd: (chosen: File[]) => void
  onRemove: (id: string) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  if (!canAdd && files.length === 0) return null
  return (
    <div className="flex flex-col gap-2">
      {files.length > 0 && (
        <ul aria-label="Files to send" className="space-y-1">
          {files.map((file) => (
            <li key={file.id} className="flex items-center gap-2 text-sm text-foreground">
              <Paperclip className="size-3.5 shrink-0 text-subtle" aria-hidden />
              <span className="min-w-0 break-words">{file.name}</span>
              <span className="shrink-0 text-xs text-subtle">{formatSize(file.size)}</span>
              <Button
                variant="ghost"
                size="icon"
                className="ml-auto"
                aria-label={`Remove ${file.name}`}
                disabled={disabled}
                onClick={() => onRemove(file.id)}
              >
                <X className="size-4" aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {canAdd && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <input
            ref={input}
            type="file"
            multiple
            hidden
            aria-label="Files to attach"
            onChange={(event) => {
              const chosen = [...(event.target.files ?? [])]
              event.target.value = '' // so the same file can be chosen again
              if (chosen.length > 0) onAdd(chosen)
            }}
          />
          <Button
            variant="secondary"
            size="sm"
            disabled={disabled}
            aria-describedby="files-hint"
            onClick={() => input.current?.click()}
          >
            <Paperclip className="size-3.5" aria-hidden />
            {adding ? 'Attaching…' : 'Attach files'}
          </Button>
          <p id="files-hint" className="text-xs text-subtle">
            Up to {formatSize(FILES_MAX_BYTES)} in all. No model sees them. They are deleted here
            once sent, or after 30 days.
          </p>
        </div>
      )}
    </div>
  )
}
