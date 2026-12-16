import { useQuery } from '@tanstack/react-query'
import {
  CornerDownLeft,
  LayoutDashboard,
  ListTodo,
  MessageSquare,
  Plus,
  Search,
  Settings,
  type LucideIcon,
} from 'lucide-react'
import { useId, useRef, useState, type KeyboardEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { z } from 'zod'

import { apiFetch } from '@/api/client'
import { withQuery } from '@/api/query'
import { useDebounced } from '@/lib/useDebounced'
import { useModal } from '@/lib/useModal'
import { cn } from '@/lib/utils'

const hitSchema = z.object({
  type: z.literal('task'),
  id: z.string(),
  title: z.string(),
  detail: z.string().nullable(),
})
const searchSchema = z.object({ items: z.array(hitSchema) })
type Hit = z.infer<typeof hitSchema>

async function fetchSearch(q: string): Promise<Hit[]> {
  return searchSchema.parse(await apiFetch<unknown>(withQuery('/search', { q }))).items
}

interface Command {
  key: string
  label: string
  hint: string
  icon: LucideIcon
  to: string
}

const ACTIONS: Command[] = [
  { key: 'new-task', label: 'New task', hint: 'Create', icon: Plus, to: '/tasks?new=1' },
  {
    key: 'new-chat',
    label: 'New conversation',
    hint: 'Create',
    icon: Plus,
    to: '/assistant/new',
  },
  { key: 'go-overview', label: 'Overview', hint: 'Go to', icon: LayoutDashboard, to: '/' },
  { key: 'go-tasks', label: 'Tasks', hint: 'Go to', icon: ListTodo, to: '/tasks' },
  {
    key: 'go-today',
    label: 'Tasks due today',
    hint: 'Go to',
    icon: ListTodo,
    to: '/tasks?view=today',
  },
  {
    key: 'go-assistant',
    label: 'AI Assistant',
    hint: 'Go to',
    icon: MessageSquare,
    to: '/assistant',
  },
  { key: 'go-settings', label: 'Settings', hint: 'Go to', icon: Settings, to: '/settings' },
]

const HIT: Record<Hit['type'], { icon: LucideIcon; hint: string; to: (id: string) => string }> = {
  task: { icon: ListTodo, hint: 'Task', to: (id) => `/tasks?task=${id}` },
}

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const panelRef = useRef<HTMLDivElement>(null)
  useModal(open, onClose, panelRef)
  if (!open) return null
  // Mounted only while open, so every opening starts with an empty query.
  return <Palette panelRef={panelRef} onClose={onClose} />
}

function Palette({
  panelRef,
  onClose,
}: {
  panelRef: React.RefObject<HTMLDivElement | null>
  onClose: () => void
}) {
  const navigate = useNavigate()
  const listId = useId()
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const term = useDebounced(query.trim(), 150)

  const search = useQuery({
    queryKey: ['search', term],
    queryFn: () => fetchSearch(term),
    enabled: term.length > 0,
    staleTime: 10_000,
  })

  const needle = query.trim().toLowerCase()
  const commands: Command[] = [
    ...ACTIONS.filter((action) => `${action.hint} ${action.label}`.toLowerCase().includes(needle)),
    ...(needle && term === query.trim() ? (search.data ?? []) : []).map((hit) => ({
      key: `${hit.type}-${hit.id}`,
      label: hit.title,
      hint: HIT[hit.type].hint,
      icon: HIT[hit.type].icon,
      to: HIT[hit.type].to(hit.id),
    })),
  ]
  const current = Math.min(active, Math.max(commands.length - 1, 0))
  const searching = needle !== '' && (term !== query.trim() || search.isFetching)

  const run = (command: Command | undefined) => {
    if (!command) return
    onClose()
    void navigate(command.to)
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (commands.length === 0) return
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((current + step + commands.length) % commands.length)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      run(commands[current])
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center p-4 pt-[12vh]">
      <div
        aria-hidden="true"
        onClick={onClose}
        className="animate-fade-in absolute inset-0 bg-black/60 backdrop-blur-[2px]"
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        className="animate-fade-in relative flex max-h-[70vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-border bg-panel shadow-2xl shadow-black/60"
      >
        <div className="flex items-center gap-3 border-b border-border/70 px-4">
          <Search className="size-4 shrink-0 text-subtle" aria-hidden />
          <input
            data-autofocus
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-activedescendant={commands[current] ? `${listId}-${current}` : undefined}
            aria-label="Search or run a command"
            placeholder="Search tasks or run a command"
            value={query}
            maxLength={120}
            onChange={(event) => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={onKeyDown}
            className="h-12 min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-subtle"
          />
          <kbd className="hidden rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-subtle sm:block">
            Esc
          </kbd>
        </div>

        <ul id={listId} role="listbox" aria-label="Results" className="overflow-y-auto p-2">
          {commands.map((command, index) => {
            const Icon = command.icon
            const selected = index === current
            return (
              <li
                key={command.key}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={selected}
                onMouseMove={() => setActive(index)}
                onClick={() => run(command)}
                className={cn(
                  'flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2.5 text-sm',
                  selected ? 'bg-accent/10 text-foreground' : 'text-muted',
                )}
              >
                <Icon
                  className={cn('size-4 shrink-0', selected ? 'text-accent' : 'text-subtle')}
                  aria-hidden
                />
                <span className="min-w-0 flex-1 truncate">{command.label}</span>
                <span className="shrink-0 text-xs text-subtle">{command.hint}</span>
                {selected && (
                  <CornerDownLeft className="size-3.5 shrink-0 text-subtle" aria-hidden />
                )}
              </li>
            )
          })}
        </ul>

        <p role="status" className="border-t border-border/70 px-4 py-2 text-xs text-subtle">
          {searching
            ? 'Searching…'
            : search.isError && needle
              ? 'Search is unavailable right now.'
              : commands.length === 0
                ? 'No results.'
                : '↑↓ to move · Enter to open · Esc to close'}
        </p>
      </div>
    </div>
  )
}
