import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { Input } from '@/components/ui/Input'
import { Select } from '@/components/ui/Select'
import { Textarea } from '@/components/ui/Textarea'

import {
  PRIORITY_LABELS,
  STATUS_LABELS,
  TASK_PRIORITIES,
  TASK_STATUSES,
  taskInputSchema,
  toChanges,
  type Task,
  type TaskInput,
} from './api'
import { useCreateTask, useDeleteTask, useUpdateTask } from './useTasks'

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) return 'Unable to reach the server. Try again.'
    if (error.status === 404) return 'This task no longer exists.'
    if (error.status === 422) return 'Some fields are invalid. Check them and try again.'
  }
  return 'Something went wrong. Try again.'
}

interface TaskDialogProps {
  open: boolean
  onClose: () => void
  /** The task to edit; omit to create a new one. */
  task?: Task | undefined
  /** Initial values when creating. */
  defaults?: Partial<TaskInput> | undefined
}

export function TaskDialog({ open, onClose, task, defaults }: TaskDialogProps) {
  return (
    <Dialog open={open} onClose={onClose} title={task ? 'Edit task' : 'New task'}>
      {/* Keyed so the form starts fresh for each task. */}
      <TaskForm key={task?.id ?? 'new'} task={task} defaults={defaults} onClose={onClose} />
    </Dialog>
  )
}

function TaskForm({ task, defaults, onClose }: Omit<TaskDialogProps, 'open'>) {
  const create = useCreateTask()
  const update = useUpdateTask()
  const remove = useDeleteTask()
  const [confirmingDelete, setConfirmingDelete] = useState(false)

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<TaskInput>({
    resolver: zodResolver(taskInputSchema),
    defaultValues: task
      ? {
          title: task.title,
          description: task.description ?? '',
          status: task.status,
          priority: task.priority,
          due_date: task.due_date ?? '',
        }
      : {
          title: '',
          description: '',
          status: 'todo',
          priority: 'medium',
          due_date: '',
          ...defaults,
        },
  })

  const submit = handleSubmit((values) => {
    const changes = toChanges(values)
    if (task) update.mutate({ id: task.id, changes }, { onSuccess: onClose })
    else create.mutate(changes, { onSuccess: onClose })
  })
  const pending = create.isPending || update.isPending || remove.isPending
  const error = create.error ?? update.error ?? remove.error

  return (
    <form onSubmit={(e) => void submit(e)} noValidate className="flex flex-col gap-5">
      <div className="flex flex-col gap-1.5">
        <label htmlFor="task-title" className="text-sm font-medium text-foreground">
          Title
        </label>
        <Input
          id="task-title"
          data-autofocus
          maxLength={200}
          placeholder="What needs doing?"
          aria-invalid={errors.title ? true : undefined}
          aria-describedby={errors.title ? 'task-title-error' : undefined}
          {...register('title')}
        />
        {errors.title && (
          <p id="task-title-error" role="alert" className="text-xs text-danger">
            {errors.title.message}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-1.5">
        <label htmlFor="task-description" className="text-sm font-medium text-foreground">
          Notes <span className="font-normal text-subtle">(optional)</span>
        </label>
        <Textarea
          id="task-description"
          rows={3}
          maxLength={4000}
          aria-invalid={errors.description ? true : undefined}
          {...register('description')}
        />
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <div className="flex flex-col gap-1.5">
          <label htmlFor="task-due" className="text-sm font-medium text-foreground">
            Due date
          </label>
          <Input id="task-due" type="date" {...register('due_date')} />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="task-priority" className="text-sm font-medium text-foreground">
            Priority
          </label>
          <Select id="task-priority" {...register('priority')}>
            {TASK_PRIORITIES.map((priority) => (
              <option key={priority} value={priority}>
                {PRIORITY_LABELS[priority]}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="task-status" className="text-sm font-medium text-foreground">
            Status
          </label>
          <Select id="task-status" {...register('status')}>
            {TASK_STATUSES.map((status) => (
              <option key={status} value={status}>
                {STATUS_LABELS[status]}
              </option>
            ))}
          </Select>
        </div>
      </div>

      {error != null && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(error)}
        </p>
      )}

      <div className="flex flex-col-reverse gap-2 border-t border-border/70 pt-5 sm:flex-row sm:items-center">
        {task && (
          <Button
            variant={confirmingDelete ? 'danger' : 'ghost'}
            disabled={pending}
            className="sm:mr-auto"
            onClick={() =>
              confirmingDelete
                ? remove.mutate(task.id, { onSuccess: onClose })
                : setConfirmingDelete(true)
            }
          >
            {confirmingDelete ? 'Click again to delete' : 'Delete'}
          </Button>
        )}
        <Button variant="ghost" onClick={onClose} className={task ? undefined : 'sm:ml-auto'}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending}>
          {task
            ? update.isPending
              ? 'Saving…'
              : 'Save changes'
            : create.isPending
              ? 'Adding…'
              : 'Add task'}
        </Button>
      </div>
    </form>
  )
}
