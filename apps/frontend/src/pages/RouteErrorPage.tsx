import { useEffect } from 'react'
import { useRouteError } from 'react-router-dom'

import { Button } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { EmptyState } from '@/components/ui/EmptyState'
import { AlertTriangle } from '@/components/ui/icons'

/** Shown instead of React Router's default crash screen when a route fails to render. */
export function RouteErrorPage() {
  const error = useRouteError()
  useEffect(() => {
    console.error(error)
  }, [error])

  return (
    <div role="alert" className="grid min-h-[50vh] place-items-center bg-background p-6">
      <Card className="w-full max-w-md p-6">
        <EmptyState
          icon={AlertTriangle}
          title="Something went wrong"
          description="This page failed to load. Your data is safe; reloading usually fixes it."
          action={
            <Button variant="secondary" size="sm" onClick={() => window.location.reload()}>
              Reload
            </Button>
          }
        />
      </Card>
    </div>
  )
}
