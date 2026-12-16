import { LogOut, X } from 'lucide-react'
import { Link, NavLink } from 'react-router-dom'

import { Avatar } from '@/components/ui/Avatar'
import { Brand } from '@/components/ui/Brand'
import { cn } from '@/lib/utils'

import { navigationSections, type NavigationItem } from './navigation'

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
    <div className={cn('liquid-glass-chrome flex h-full flex-col', className)}>
      <div className="flex h-16 shrink-0 items-center justify-between gap-2 px-4">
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
        {navigationSections.map((section, index) => (
          <div
            key={section.title}
            className={
              index === navigationSections.length - 1
                ? 'mt-4 border-t border-border pt-4'
                : 'pt-1 first:pt-2'
            }
          >
            <ul aria-label={section.title} className="space-y-1">
              {section.items.map((item) => (
                <li key={item.label}>
                  <SidebarItem item={item} onNavigate={onNavigate} />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>

      <div className="shrink-0 border-t border-border p-3">
        <div className="liquid-glass-control flex items-center gap-3 rounded-xl p-2.5">
          <Avatar name={displayName} />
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

  if (item.to) {
    return (
      <NavLink
        to={item.to}
        end={item.to === '/'}
        onClick={onNavigate}
        className={({ isActive }) =>
          cn(
            'group relative flex h-9 items-center gap-2.5 rounded-lg border px-3 text-sm transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none',
            isActive
              ? 'liquid-glass-control rounded-xl font-medium text-foreground'
              : 'border-transparent text-muted hover:bg-white/[0.06] hover:text-foreground',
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

  return (
    <span
      aria-disabled="true"
      title={item.soon ? 'Coming soon' : undefined}
      className="flex h-9 items-center gap-2.5 rounded-lg px-3 text-sm text-subtle select-none"
    >
      <Icon aria-hidden className="size-4 shrink-0 text-subtle/60" />
      <span className="flex-1 truncate">{item.label}</span>
      {item.soon && <span className="font-mono text-[11px] text-subtle">Soon</span>}
    </span>
  )
}
