import { Menu, Search } from '@/components/ui/icons'
import { NotificationBell } from '@/features/notifications/NotificationBell'

interface TopbarProps {
  pageTitle: string
  isNavigationOpen: boolean
  onOpenNavigation: () => void
  onOpenPalette: () => void
}

export function Topbar({
  pageTitle,
  isNavigationOpen,
  onOpenNavigation,
  onOpenPalette,
}: TopbarProps) {
  return (
    <header className="sticky top-0 z-30 border-border bg-background max-lg:border-b">
      <div className="mx-auto flex h-14 max-w-[105rem] items-center gap-2 px-4 sm:px-6 lg:px-8">
        <button
          type="button"
          onClick={onOpenNavigation}
          aria-label="Open navigation"
          aria-haspopup="dialog"
          aria-expanded={isNavigationOpen}
          aria-controls={isNavigationOpen ? 'mobile-navigation' : undefined}
          className="grid size-9 shrink-0 place-items-center rounded-lg text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none lg:hidden"
        >
          <Menu className="size-4" aria-hidden />
        </button>

        {/* Pages repeat their title as a heading; the bar only names the page on small screens. */}
        <p className="min-w-0 flex-1 truncate text-sm font-medium text-foreground lg:hidden">
          {pageTitle}
        </p>

        <button
          type="button"
          onClick={onOpenPalette}
          aria-label="Search or run a command"
          aria-keyshortcuts="Control+K Meta+K"
          className="flex h-9 items-center gap-2 rounded-lg px-2.5 text-sm text-subtle transition-colors hover:bg-elevated hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none sm:w-64 sm:border sm:border-border lg:mr-auto"
        >
          <Search className="size-4 shrink-0" aria-hidden />
          <span className="hidden flex-1 text-left sm:inline">Search</span>
          <kbd className="hidden font-sans text-xs sm:inline">Ctrl K</kbd>
        </button>
        <NotificationBell />
      </div>
    </header>
  )
}
