import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'

import { registerSchema, type RegisterInput } from './api'
import { useRegister } from './useAuth'

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) return 'Unable to reach the server. Try again.'
    if (error.code === 'invalid_registration_code') return 'Invalid registration code.'
    if (error.code === 'registration_closed') return 'Registration is closed.'
    if (error.code === 'email_taken') return 'That email is already registered.'
    if (error.status === 422) return 'Check the details and try again.'
    if (error.status === 429) return 'Too many attempts. Please wait a few minutes and try again.'
  }
  return 'Something went wrong. Try again.'
}

const FIELDS = [
  { name: 'display_name', label: 'Name', type: 'text', autoComplete: 'name' },
  { name: 'email', label: 'Email', type: 'email', autoComplete: 'username' },
  { name: 'password', label: 'Password', type: 'password', autoComplete: 'new-password' },
  { name: 'code', label: 'Registration code', type: 'password', autoComplete: 'off' },
] as const

export function RegisterForm({ onSuccess }: { onSuccess: () => void }) {
  const create = useRegister()
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<RegisterInput>({ resolver: zodResolver(registerSchema) })

  const submit = handleSubmit((values) => {
    create.mutate(values, { onSuccess })
  })

  return (
    <form onSubmit={(e) => void submit(e)} noValidate className="flex flex-col gap-5">
      {FIELDS.map(({ name, label, type, autoComplete }) => (
        <div key={name} className="flex flex-col gap-1.5">
          <label htmlFor={name} className="text-sm font-medium text-foreground">
            {label}
          </label>
          <Input
            id={name}
            type={type}
            autoComplete={autoComplete}
            aria-invalid={errors[name] ? true : undefined}
            aria-describedby={errors[name] ? `${name}-error` : undefined}
            {...register(name)}
          />
          {errors[name] && (
            <p id={`${name}-error`} role="alert" className="text-xs text-danger">
              {errors[name].message}
            </p>
          )}
        </div>
      ))}

      {create.isError && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(create.error)}
        </p>
      )}

      <Button type="submit" disabled={create.isPending} className="w-full">
        {create.isPending ? 'Creating account…' : 'Create account'}
      </Button>
    </form>
  )
}
