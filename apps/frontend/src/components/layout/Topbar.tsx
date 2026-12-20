import { Menu, Search } from 'lucide-react'

import { Avatar } from '@/components/ui/Avatar'
import { NotificationBell } from '@/features/notifications/NotificationBell'

interface TopbarProps {
  pageTitle: string
  displayName: string
  isNavigationOpen: boolean
  onOpenNavigation: () => void
  onOpenPalette: () => void
}

export function Topbar({
  pageTitle,
  displayName,
  isNavigationOpen,
  onOpenNavigation,
  onOpenPalette,
}: TopbarProps) {
  return (
    <header className="liquid-glass-topbar sticky top-0 z-30 border-b border-border">
      <div className="flex h-16 items-center gap-3 px-4 sm:px-6 lg:px-8">
        <button
          type="button"
          onClick={onOpenNavigation}
          aria-label="Open navigation"
          aria-haspopup="dialog"
          aria-expanded={isNavigationOpen}
          aria-controls={isNavigationOpen ? 'mobile-navigation' : undefined}
          className="grid size-9 shrink-0 place-items-center rounded-lg border border-border bg-surface text-muted transition-colors hover:border-foreground/15 hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none lg:hidden"
        >
          <Menu className="size-4" aria-hidden />
        </button>

        {/* Pages repeat their title as a heading; the bar only names the page on small screens. */}
        <p className="min-w-0 truncate text-sm font-medium text-foreground lg:hidden">
          {pageTitle}
        </p>

        <div className="ml-auto flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onOpenPalette}
            aria-label="Search or run a command"
            aria-keyshortcuts="Control+K Meta+K"
            className="liquid-glass-control flex h-9 items-center gap-2 rounded-xl px-3 text-xs text-muted transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none sm:w-56"
          >
            <Search className="size-4 shrink-0" aria-hidden />
            <span className="hidden flex-1 text-left sm:inline">Search</span>
            <kbd className="hidden rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-muted sm:inline">
              Ctrl K
            </kbd>
          </button>
          <NotificationBell />
          <span title={`Signed in as ${displayName}`} className="inline-flex shrink-0 items-center">
            <Avatar name={displayName} size="sm" />
            <span className="sr-only">Signed in as {displayName}</span>
          </span>
        </div>
      </div>
    </header>
  )
}
