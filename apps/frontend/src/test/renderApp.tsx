import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'

import { useSessionExpiryHandler } from '@/features/auth/useAuth'
import { routes } from '@/routes'

function Expiry() {
  useSessionExpiryHandler()
  return null
}

/** Render the whole application at `path` with a fresh cache; returns the router. */
export function renderApp(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <QueryClientProvider client={client}>
      <Expiry />
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}
