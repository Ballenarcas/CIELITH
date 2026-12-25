import { Link, NavLink } from 'react-router-dom'

import { Avatar } from '@/components/ui/Avatar'
import { Brand } from '@/components/ui/Brand'
import { LogOut, X } from '@/components/ui/icons'
import { cn } from '@/lib/utils'

import { navigation, type NavigationItem } from './navigation'

interface SidebarProps {
  displayName: string
  email: string
  onSignOut: () => void
  isSigningOut: boolean
  onNavigate?: () => void
  onClose?: () => void
  className?: string
}

export function Sidebar({
  displayName,
  email,
  onSignOut,
  isSigningOut,
  onNavigate,
  onClose,
  className,
}: SidebarProps) {
  return (
    <div className={cn('flex h-full flex-col bg-sidebar', className)}>
      <div className="flex h-14 shrink-0 items-center justify-between gap-2 px-4">
        <Link
          to="/"
          onClick={onNavigate}
          aria-label="CIELITH home"
          className="rounded-lg focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
        >
          <Brand />
        </Link>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            data-autofocus
            aria-label="Close navigation"
            className="grid size-8 place-items-center rounded-md text-subtle transition-colors hover:bg-white/[0.05] hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
          >
            <X className="size-4" aria-hidden />
          </button>
        )}
      </div>

      <nav aria-label="Main navigation" className="flex-1 overflow-y-auto px-3 pb-4">
        <ul className="space-y-0.5">
          {navigation.map((item) => (
            <li key={item.to}>
              <SidebarItem item={item} onNavigate={onNavigate} />
            </li>
          ))}
        </ul>
      </nav>

      <div className="shrink-0 border-t border-border p-3">
        <div className="flex items-center gap-3 px-1">
          <Avatar name={displayName} size="sm" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-foreground">{displayName}</p>
            <p className="truncate text-xs text-subtle">{email}</p>
          </div>
          <button
            type="button"
            onClick={onSignOut}
            disabled={isSigningOut}
            aria-label="Sign out"
            title="Sign out"
            className="grid size-8 shrink-0 place-items-center rounded-md text-subtle transition-colors hover:bg-white/[0.05] hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45"
          >
            <LogOut className="size-4" aria-hidden />
          </button>
        </div>
      </div>
    </div>
  )
}

function SidebarItem({
  item,
  onNavigate,
}: {
  item: NavigationItem
  onNavigate?: (() => void) | undefined
}) {
  const Icon = item.icon

  return (
    <NavLink
      to={item.to}
      end={item.to === '/'}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          'group flex h-9 items-center gap-2.5 rounded-lg px-3 text-sm transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none',
          isActive
            ? 'bg-elevated font-medium text-foreground'
            : 'text-muted hover:bg-white/[0.04] hover:text-foreground',
        )
      }
    >
      {({ isActive }) => (
        <>
          <Icon
            aria-hidden
            className={cn(
              'size-4 shrink-0 transition-colors',
              isActive ? 'text-accent' : 'text-subtle group-hover:text-muted',
            )}
          />
          <span className="truncate">{item.label}</span>
        </>
      )}
    </NavLink>
  )
}
