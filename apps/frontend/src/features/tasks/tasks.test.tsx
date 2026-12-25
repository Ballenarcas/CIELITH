import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { addDays, describeDue, todayIn } from '@/lib/dates'
import { fakeApi, serverError, task } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

const today = todayIn('UTC')
const list = (name: string) => screen.findByRole('list', { name })
// Open tasks come in three lists.
const open = () => screen.findByRole('group', { name: 'Open tasks' })

afterEach(() => setCsrfToken(null))

describe('date helpers', () => {
  it('describes due days relative to today', () => {
    expect(describeDue('2026-11-12', '2026-11-12', 'en-GB')).toEqual({
      label: 'Today',
      tone: 'today',
    })
    expect(describeDue('2026-11-13', '2026-11-12', 'en-GB').label).toBe('Tomorrow')
    expect(describeDue('2026-11-15', '2026-11-12', 'en-GB').label).toBe('Sunday')
    expect(describeDue('2026-11-10', '2026-11-12', 'en-GB')).toEqual({
      label: '10 Nov',
      tone: 'overdue',
    })
    expect(describeDue('2027-01-03', '2026-11-12', 'en-GB').label).toBe('3 Jan 2027')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(todayIn('Europe/Madrid', new Date('2026-11-12T23:30:00Z'))).toBe('2026-11-13')
    expect(todayIn('Not/AZone', new Date('2026-11-12T12:00:00Z'))).toMatch(/^2026-11-1[123]$/)
  })
})

describe('tasks page', () => {
  it('lists open tasks with due date and priority', async () => {
    fakeApi({
      tasks: [
        task({ title: 'Pay rent', due_date: addDays(today, -1), priority: 'high' }),
        task({ title: 'Paint wall', due_date: today }),
        task({ title: 'Old chore', status: 'done', completed_at: '2026-11-01T09:00:00Z' }),
      ],
    })
    renderApp('/tasks')

    const items = within(await open()).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(within(items[0]!).getByText('Pay rent')).toBeInTheDocument()
    expect(within(items[0]!).getByText('Overdue:')).toBeInTheDocument()
    expect(within(items[0]!).getByText('High priority')).toBeInTheDocument()
    expect(within(items[1]!).getByText('Today')).toBeInTheDocument()
    expect(screen.queryByText('Old chore')).not.toBeInTheDocument()
  })

  it('groups open tasks by when they have to be done', async () => {
    fakeApi({
      tasks: [
        task({ title: 'Overdue', due_date: addDays(today, -1) }),
        task({ title: 'Started', status: 'in_progress', due_date: addDays(today, 9) }),
        task({ title: 'Next week', due_date: addDays(today, 7) }),
      ],
    })
    renderApp('/tasks')
    const titles = async (name: string) =>
      within(await list(name))
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    expect(await titles('Today')).toEqual([
      expect.stringContaining('Overdue'),
      expect.stringContaining('Started'),
    ])
    expect(await titles('Later')).toEqual([expect.stringContaining('Next week')])
    expect(screen.queryByRole('list', { name: 'No date' })).not.toBeInTheDocument()
  })

  it('captures a task with one line and keeps the input ready', async () => {
    const api = fakeApi()
    renderApp('/tasks')
    expect(await screen.findByText('No open tasks')).toBeInTheDocument()

    const input = screen.getByRole('textbox', { name: 'New task title' })
    await userEvent.type(input, '  Call the bank {Enter}')

    expect(within(await open()).getByText('Call the bank')).toBeInTheDocument()
    await waitFor(() => expect(input).toHaveValue(''))
    const [post] = api.sent('POST', '/tasks')
    expect(post?.body).toEqual({ title: 'Call the bank' })
    expect(post?.csrf).toBe('csrf-1')
  })

  it('completes a task from its checkbox and moves it to Done', async () => {
    const api = fakeApi({ tasks: [task({ title: 'Send invoice' })] })
    renderApp('/tasks')

    await userEvent.click(
      await screen.findByRole('checkbox', { name: 'Mark “Send invoice” as done' }),
    )
    expect(await screen.findByText('No open tasks')).toBeInTheDocument()
    expect(api.sent('PATCH', '/tasks')[0]?.body).toEqual({ status: 'done' })

    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    const done = await screen.findByRole('checkbox', { name: 'Mark “Send invoice” as not done' })
    expect(done).toBeChecked()
    await userEvent.click(done)
    await waitFor(() => expect(api.sent('PATCH', '/tasks')[1]?.body).toEqual({ status: 'todo' }))
  })

  it('restores the task when completing it fails', async () => {
    const t = task({ title: 'Flaky' })
    fakeApi({ tasks: [t] }, { [`PATCH /tasks/${t.id}`]: serverError })
    renderApp('/tasks')

    const box = await screen.findByRole('checkbox', { name: /Flaky/ })
    await userEvent.click(box)
    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: 'Mark “Flaky” as done' })).not.toBeChecked(),
    )
  })

  it('filters by view and search through the API', async () => {
    const api = fakeApi({
      tasks: [
        task({ title: 'Due now', due_date: today }),
        task({ title: 'Due later', due_date: addDays(today, 3) }),
        task({ title: 'Someday' }),
      ],
    })
    const router = renderApp('/tasks')
    await open()
    const last = () => api.sent('GET', '/tasks').at(-1)!.url.searchParams

    await userEvent.click(screen.getByRole('button', { name: 'Today' }))
    await waitFor(() => expect(last().get('due_to')).toBe(today))
    expect(last().get('open')).toBe('true')
    expect(within(await list('Today tasks')).getAllByRole('listitem')).toHaveLength(1)
    expect(router.state.location.search).toBe('?view=today')

    // Quick add in the Today view schedules the task for today.
    await userEvent.type(screen.getByRole('textbox', { name: 'New task title' }), 'Now{Enter}')
    await waitFor(() =>
      expect(api.sent('POST', '/tasks')[0]?.body).toEqual({ title: 'Now', due_date: today }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Upcoming' }))
    await waitFor(() => expect(last().get('due_from')).toBe(addDays(today, 1)))
    expect(within(await list('Upcoming tasks')).getByText('Due later')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Open' }))

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search tasks' }), 'zzz')
    expect(await screen.findByText('No matching tasks')).toBeInTheDocument()
    expect(last().get('q')).toBe('zzz')
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    await waitFor(async () => expect(within(await open()).getAllByRole('listitem')).toHaveLength(4))
  })

  it('creates a detailed task from the dialog', async () => {
    const api = fakeApi()
    renderApp('/tasks')
    await userEvent.click(await screen.findByRole('button', { name: 'New task' }))
    const dialog = screen.getByRole('dialog', { name: 'New task' })
    expect(within(dialog).getByLabelText('Title')).toHaveFocus()

    await userEvent.click(within(dialog).getByRole('button', { name: 'Add task' }))
    expect(await within(dialog).findByText('Give the task a title.')).toBeInTheDocument()
    expect(api.sent('POST', '/tasks')).toHaveLength(0)

    await userEvent.type(within(dialog).getByLabelText('Title'), 'Plan trip')
    await userEvent.type(within(dialog).getByLabelText('Due date'), '2026-12-24')
    await userEvent.selectOptions(within(dialog).getByLabelText('Priority'), 'high')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add task' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(api.sent('POST', '/tasks')[0]?.body).toEqual({
      title: 'Plan trip',
      description: null,
      status: 'todo',
      priority: 'high',
      due_date: '2026-12-24',
    })
  })

  it('edits and deletes a task, asking twice before deleting', async () => {
    const t = task({ title: 'Draft email', description: 'To the landlord' })
    const api = fakeApi({ tasks: [t] })
    renderApp('/tasks')

    await userEvent.click(await screen.findByRole('button', { name: 'Draft email' }))
    let dialog = screen.getByRole('dialog', { name: 'Edit task' })
    const title = within(dialog).getByLabelText('Title')
    expect(title).toHaveValue('Draft email')
    await userEvent.clear(title)
    await userEvent.type(title, 'Send email')
    await userEvent.selectOptions(within(dialog).getByLabelText('Status'), 'in_progress')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(api.sent('PATCH', '/tasks')[0]?.body).toMatchObject({
      title: 'Send email',
      status: 'in_progress',
      description: 'To the landlord',
    })
    expect(await screen.findByText('In progress')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Send email/ }))
    dialog = screen.getByRole('dialog', { name: 'Edit task' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    expect(api.sent('DELETE', '/tasks')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Click again to delete' }))
    expect(await screen.findByText('No open tasks')).toBeInTheDocument()
    expect(api.sent('DELETE', '/tasks')).toHaveLength(1)
  })

  it('opens a task from a deep link', async () => {
    const t = task({ title: 'Linked task' })
    fakeApi({ tasks: [t] })
    const router = renderApp(`/tasks?task=${t.id}`)

    const dialog = await screen.findByRole('dialog', { name: 'Edit task' })
    expect(within(dialog).getByLabelText('Title')).toHaveValue('Linked task')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(router.state.location.search).toBe(''))
  })

  it('shows an error with retry when tasks cannot be loaded', async () => {
    let failing = true
    fakeApi(
      { tasks: [task({ title: 'Recovered' })] },
      {
        'GET /tasks': () =>
          failing
            ? serverError()
            : Response.json({
                items: [task({ title: 'Recovered' })],
                total: 1,
                limit: 100,
                offset: 0,
              }),
      },
    )
    renderApp('/tasks')
    expect(await screen.findByText('Tasks could not be loaded.')).toBeInTheDocument()
    failing = false
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Recovered')).toBeInTheDocument()
  })
})
