import { render, screen } from '@testing-library/react'
import { createMemoryRouter, Link, Outlet, RouterProvider } from 'react-router-dom'

import { RouteErrorPage } from './RouteErrorPage'

function Boom(): never {
  throw new Error('render failed')
}

describe('route error boundary', () => {
  it('replaces a crashing page but keeps the surrounding layout', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const router = createMemoryRouter([
      {
        element: (
          <div>
            <Link to="/">Home</Link>
            <Outlet />
          </div>
        ),
        children: [
          { errorElement: <RouteErrorPage />, children: [{ index: true, element: <Boom /> }] },
        ],
      },
    ])
    render(<RouterProvider router={router} />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Home' })).toBeInTheDocument()
    vi.restoreAllMocks()
  })
})
