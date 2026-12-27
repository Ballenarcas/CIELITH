import { Navigate, Outlet, useLocation } from 'react-router-dom'

import { Button } from '@/components/ui/Button'
import { BrandMark } from '@/components/ui/Brand'
import { ChatProvider } from '@/features/chat/ChatProvider'

import { useCurrentUser } from './useAuth'

/** Route guard: renders child routes only for an authenticated user. */
export function RequireAuth() {
  const { data, isPending, refetch } = useCurrentUser()
  const location = useLocation()

  if (isPending) {
    return (
      <div role="status" className="grid min-h-screen place-items-center bg-background px-6">
        <div className="flex flex-col items-center gap-4 text-sm text-muted">
          <BrandMark className="size-10" />
          <span>Loading workspace…</span>
        </div>
      </div>
    )
  }

  // Not when a later check fails: that would close the page the owner is using.
  if (data === undefined) {
    return (
      <div
        role="alert"
        className="grid min-h-screen place-items-center bg-background px-6 text-center"
      >
        <div className="flex max-w-sm flex-col items-center gap-4">
          <BrandMark className="size-10" />
          <div className="space-y-1">
            <p className="text-sm font-medium text-foreground">Unable to reach the server.</p>
            <p className="text-sm text-muted">
              Check your connection and that the server is on, then try again.
            </p>
          </div>
          <Button variant="secondary" onClick={() => void refetch()}>
            Retry
          </Button>
        </div>
      </div>
    )
  }

  if (!data)
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  return (
    <ChatProvider>
      <Outlet />
    </ChatProvider>
  )
}
