import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { addDays, todayIn } from '@/lib/dates'
import { fakeApi, serverError, task } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

const today = todayIn('UTC')

afterEach(() => setCsrfToken(null))

function seed() {
  return {
    api: fakeApi({
      tasks: [
        task({ title: 'Water plants', due_date: today }),
        task({ title: 'Late bill', due_date: addDays(today, -3) }),
        task({ title: 'Order seeds', due_date: addDays(today, 2) }),
        task({ title: 'Far away', due_date: addDays(today, 30) }),
        task({ title: 'Mowed lawn', status: 'done' }),
      ],
    }),
  }
}

describe('dashboard', () => {
  it('summarises today and the coming week', async () => {
    seed()
    renderApp('/')
    const main = await screen.findByRole('main')

    expect(await within(main).findByText('2 tasks need your attention today.')).toBeInTheDocument()

    const focus = await within(main).findByRole('list', {
      name: 'Due today, overdue or in progress',
    })
    expect(within(focus).getByText('Water plants')).toBeInTheDocument()
    expect(within(focus).getByText('Late bill')).toBeInTheDocument()

    const upcoming = await within(main).findByRole('list', { name: 'Due in the next 7 days' })
    expect(within(upcoming).getByText('Order seeds')).toBeInTheDocument()
    expect(within(main).queryByText('Far away')).not.toBeInTheDocument()
  })

  it('shows what is in progress in Today, whatever its date, and only there', async () => {
    const soon = addDays(todayIn('UTC'), 3)
    fakeApi({
      tasks: [
        task({ title: 'Started', status: 'in_progress' }),
        task({ title: 'Started, due soon', status: 'in_progress', due_date: soon }),
      ],
    })
    renderApp('/')
    const today = await screen.findByRole('list', { name: 'Due today, overdue or in progress' })
    expect(within(today).getByText('Started')).toBeInTheDocument()
    expect(within(today).getByText('Started, due soon')).toBeInTheDocument()
    expect(await screen.findByText('Nothing scheduled for the coming week.')).toBeInTheDocument()
  })

  it('captures a task for today without leaving the dashboard', async () => {
    const api = fakeApi()
    renderApp('/')
    expect(await screen.findByText('You are clear for today')).toBeInTheDocument()
    expect(
      screen.getByText('Nothing is due or in progress. A good day to get ahead.'),
    ).toBeInTheDocument()

    await userEvent.type(screen.getByRole('textbox', { name: 'New task title' }), 'Stretch{Enter}')
    const focus = await screen.findByRole('list', { name: 'Due today, overdue or in progress' })
    expect(within(focus).getByText('Stretch')).toBeInTheDocument()
    expect(api.sent('POST', '/tasks')[0]?.body).toEqual({ title: 'Stretch', due_date: today })
    expect(await screen.findByText('1 task needs your attention today.')).toBeInTheDocument()
  })

  it('keeps working when one panel fails', async () => {
    fakeApi(
      { tasks: [task({ title: 'Still here', due_date: today })] },
      { 'GET /health': serverError },
    )
    renderApp('/')
    expect(await screen.findByText('Still here')).toBeInTheDocument()
  })
})

describe('command palette', () => {
  it('opens with Ctrl+K, searches tasks and opens a result with Enter', async () => {
    const { api } = seed()
    const router = renderApp('/')
    await screen.findByRole('main')

    await userEvent.keyboard('{Control>}k{/Control}')
    const palette = screen.getByRole('dialog', { name: 'Command palette' })
    const input = within(palette).getByRole('combobox')
    expect(input).toHaveFocus()
    expect(within(palette).getByRole('option', { name: /New task/ })).toHaveAttribute(
      'aria-selected',
      'true',
    )

    await userEvent.type(input, 'water')
    const options = await waitFor(() => {
      const found = within(palette).getAllByRole('option')
      expect(found).toHaveLength(1)
      return found
    })
    expect(options[0]).toHaveTextContent('Water plants')
    expect(options[0]).toHaveTextContent('Task')
    expect(api.sent('GET', '/search').at(-1)?.url.searchParams.get('q')).toBe('water')

    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/tasks'))
    expect(screen.queryByRole('dialog', { name: 'Command palette' })).not.toBeInTheDocument()
  })

  it('runs commands with the keyboard and deep-links to creation', async () => {
    fakeApi()
    const router = renderApp('/')
    await screen.findByRole('main')

    await userEvent.click(screen.getByRole('button', { name: 'Search or run a command' }))
    const palette = screen.getByRole('dialog', { name: 'Command palette' })
    // Every page of the menu can be reached from here.
    for (const page of ['Email', 'Memory', 'Activity', 'Settings']) {
      expect(
        within(palette).getByRole('option', { name: new RegExp(`^${page}`) }),
      ).toBeInTheDocument()
    }
    await userEvent.keyboard('{ArrowDown}{ArrowUp}{ArrowUp}')
    expect(within(palette).getByRole('option', { name: /Tasks due today/ })).toHaveAttribute(
      'aria-selected',
      'true',
    )

    await userEvent.type(within(palette).getByRole('combobox'), 'new task')
    expect(within(palette).getAllByRole('option')).toHaveLength(1)
    await userEvent.keyboard('{Enter}')

    expect(await screen.findByRole('dialog', { name: 'New task' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/tasks')
  })

  it('opens a task result in its editor and closes with Escape', async () => {
    seed()
    renderApp('/')
    await screen.findByRole('main')

    await userEvent.keyboard('{Control>}k{/Control}')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    await userEvent.keyboard('{Control>}k{/Control}')
    await userEvent.type(screen.getByRole('combobox'), 'seeds')
    await userEvent.click(await screen.findByRole('option', { name: /Order seeds/ }))

    const editor = await screen.findByRole('dialog', { name: 'Edit task' })
    expect(within(editor).getByLabelText('Title')).toHaveValue('Order seeds')
  })

  it('says when nothing matches', async () => {
    fakeApi()
    renderApp('/')
    await screen.findByRole('main')
    await userEvent.keyboard('{Control>}k{/Control}')
    await userEvent.type(screen.getByRole('combobox'), 'qqqq')
    expect(await screen.findByText('No results.')).toBeInTheDocument()
  })
})
