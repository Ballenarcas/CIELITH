import { useRef } from 'react'

import { useModal } from '@/lib/useModal'

import { Sidebar } from './Sidebar'

interface MobileNavProps {
  open: boolean
  onClose: () => void
  displayName: string
  email: string
  onSignOut: () => void
  isSigningOut: boolean
}

export function MobileNav({
  open,
  onClose,
  displayName,
  email,
  onSignOut,
  isSigningOut,
}: MobileNavProps) {
  const panelRef = useRef<HTMLDivElement>(null)
  useModal(open, onClose, panelRef)

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 lg:hidden">
      <div
        data-testid="mobile-nav-backdrop"
        aria-hidden="true"
        onClick={onClose}
        className="animate-fade-in absolute inset-0 bg-black/60 backdrop-blur-[2px]"
      />
      <div
        ref={panelRef}
        id="mobile-navigation"
        role="dialog"
        aria-modal="true"
        aria-label="Navigation"
        className="animate-drawer-in absolute inset-y-0 left-0 flex w-[min(20rem,85vw)] flex-col border-r border-border bg-sidebar shadow-2xl shadow-black/50"
      >
        <Sidebar
          displayName={displayName}
          email={email}
          onSignOut={onSignOut}
          isSigningOut={isSigningOut}
          onNavigate={onClose}
          onClose={onClose}
        />
      </div>
    </div>
  )
}
