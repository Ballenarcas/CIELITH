import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'

import { routes } from '@/routes'
import { fakeApi } from '@/test/fakeApi'

const mockApi = () => fakeApi()

function renderApp(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('app shell', () => {
  it('shows the authenticated account and primary navigation', async () => {
    mockApi()
    renderApp()

    expect(await screen.findByText('Ada Lovelace')).toBeInTheDocument()
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument()

    const overview = screen.getByRole('link', { name: 'Overview' })
    expect(overview).toHaveAttribute('href', '/')
    expect(overview).toHaveAttribute('aria-current', 'page')

    const navigation = screen.getByRole('navigation', { name: 'Main navigation' })
    expect(within(navigation).getByRole('link', { name: 'Tasks' })).toHaveAttribute(
      'href',
      '/tasks',
    )
    expect(within(navigation).getByRole('link', { name: 'AI Assistant' })).toHaveAttribute(
      'href',
      '/assistant',
    )
    expect(within(navigation).getByRole('link', { name: 'Settings' })).toHaveAttribute(
      'href',
      '/settings',
    )
    expect(within(navigation).getByRole('link', { name: 'Memory' })).toHaveAttribute(
      'href',
      '/memory',
    )
    for (const upcoming of ['Integrations', 'Automations']) {
      const item = within(navigation).getByText(upcoming)
      expect(item.closest('[aria-disabled="true"]')).not.toBeNull()
      expect(within(navigation).queryByRole('link', { name: upcoming })).not.toBeInTheDocument()
    }
  })

  it('keeps AI Assistant active and titled on nested conversation routes', async () => {
    mockApi()
    renderApp('/assistant/abc')

    const navigation = await screen.findByRole('navigation', { name: 'Main navigation' })
    expect(within(navigation).getByRole('link', { name: 'AI Assistant' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(navigation).getByRole('link', { name: 'Overview' })).not.toHaveAttribute(
      'aria-current',
    )
    expect(within(screen.getByRole('banner')).getByText('AI Assistant')).toBeInTheDocument()
  })

  it('renders the dashboard from real data only', async () => {
    mockApi()
    renderApp()

    const main = await screen.findByRole('main')
    expect(
      within(main).getByRole('heading', { level: 1, name: /Welcome back, Ada Lovelace/ }),
    ).toBeInTheDocument()
    for (const title of ['Today', 'Next 7 days']) {
      expect(within(main).getByRole('heading', { level: 2, name: title })).toBeInTheDocument()
    }
    // An empty workspace shows empty states, never placeholder items.
    expect(await within(main).findByText('You are clear for today')).toBeInTheDocument()
    expect(within(main).queryByText('Soon')).not.toBeInTheDocument()
    expect(await within(main).findByText('All systems operational')).toBeInTheDocument()
  })

  it('navigates to the overview from the sidebar', async () => {
    mockApi()
    const router = renderApp('/missing')

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Page not found' }),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('link', { name: 'Overview' }))

    expect(
      await screen.findByRole('heading', { level: 1, name: /Welcome back, Ada Lovelace/ }),
    ).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/')
  })

  it('opens the mobile navigation and closes it with Escape', async () => {
    mockApi()
    renderApp()
    await screen.findByText('Ada Lovelace')

    const trigger = screen.getByRole('button', { name: 'Open navigation' })
    await userEvent.click(trigger)

    const dialog = screen.getByRole('dialog', { name: 'Navigation' })
    expect(within(dialog).getByRole('button', { name: 'Close navigation' })).toHaveFocus()
    expect(document.body.style.overflow).toBe('hidden')

    await userEvent.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.body.style.overflow).toBe('')
    expect(trigger).toHaveFocus()
  })

  it('closes the mobile navigation from its controls and backdrop', async () => {
    mockApi()
    renderApp()
    await screen.findByText('Ada Lovelace')

    const trigger = screen.getByRole('button', { name: 'Open navigation' })

    await userEvent.click(trigger)
    await userEvent.click(screen.getByRole('button', { name: 'Close navigation' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    await userEvent.click(trigger)
    await userEvent.click(screen.getByTestId('mobile-nav-backdrop'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('closes the mobile navigation when a destination is selected', async () => {
    mockApi()
    renderApp()
    await screen.findByText('Ada Lovelace')

    await userEvent.click(screen.getByRole('button', { name: 'Open navigation' }))
    const dialog = screen.getByRole('dialog', { name: 'Navigation' })
    await userEvent.click(within(dialog).getByRole('link', { name: 'Overview' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})
