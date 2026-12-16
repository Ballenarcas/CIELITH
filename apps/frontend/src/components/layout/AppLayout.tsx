import { Suspense, useCallback, useEffect, useState } from 'react'
import { Outlet, useLocation } from 'react-router-dom'

import { useCurrentUser, useLogout } from '@/features/auth/useAuth'
import { CommandPalette } from '@/features/search/CommandPalette'

import { MobileNav } from './MobileNav'
import { pageTitleForPath } from './navigation'
import { Sidebar } from './Sidebar'
import { Topbar } from './Topbar'

export function AppLayout() {
  const { data } = useCurrentUser()
  const logout = useLogout()
  const location = useLocation()
  // The drawer is only open for the route where it was opened, so navigation
  // (including browser back/forward) closes it without an extra effect.
  const [navigationPath, setNavigationPath] = useState<string | null>(null)
  const isNavigationOpen = navigationPath === location.pathname

  const openNavigation = useCallback(
    () => setNavigationPath(location.pathname),
    [location.pathname],
  )
  const closeNavigation = useCallback(() => setNavigationPath(null), [])
  const signOut = useCallback(() => logout.mutate(), [logout])

  const [isPaletteOpen, setPaletteOpen] = useState(false)
  const closePalette = useCallback(() => setPaletteOpen(false), [])
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen((open) => !open)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  const displayName = data?.user.display_name ?? 'Account'
  const email = data?.user.email ?? ''

  return (
    <div className="min-h-screen">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[60] focus:rounded-lg focus:bg-elevated focus:px-4 focus:py-2 focus:text-sm focus:text-foreground focus:ring-2 focus:ring-accent focus:outline-none"
      >
        Skip to content
      </a>

      <aside className="fixed inset-y-0 left-0 z-40 hidden w-[260px] border-r border-border/70 lg:block">
        <Sidebar
          displayName={displayName}
          email={email}
          onSignOut={signOut}
          isSigningOut={logout.isPending}
        />
      </aside>

      <div className="lg:pl-[260px]" inert={isNavigationOpen || isPaletteOpen ? true : undefined}>
        <Topbar
          pageTitle={pageTitleForPath(location.pathname)}
          displayName={displayName}
          isNavigationOpen={isNavigationOpen}
          onOpenNavigation={openNavigation}
          onOpenPalette={() => setPaletteOpen(true)}
        />
        <main
          id="main-content"
          className="mx-auto w-full max-w-6xl px-4 py-8 sm:px-6 lg:px-8 lg:py-10"
        >
          <Suspense
            fallback={
              <div role="status" className="text-sm text-muted">
                Loading…
              </div>
            }
          >
            <Outlet />
          </Suspense>
        </main>
      </div>

      <CommandPalette open={isPaletteOpen} onClose={closePalette} />

      <MobileNav
        open={isNavigationOpen}
        onClose={closeNavigation}
        displayName={displayName}
        email={email}
        onSignOut={signOut}
        isSigningOut={logout.isPending}
      />
    </div>
  )
}
