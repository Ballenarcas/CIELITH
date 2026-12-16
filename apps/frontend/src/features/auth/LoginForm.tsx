import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'

import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'

import { loginSchema, type LoginInput } from './api'
import { useLogin, useSessionExpired } from './useAuth'

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) return 'Unable to reach the server. Try again.'
    if (error.status === 401) return 'Invalid email or password.'
    if (error.status === 429) return 'Too many attempts. Please wait a few minutes and try again.'
  }
  return 'Something went wrong. Try again.'
}

export function LoginForm({ onSuccess }: { onSuccess: () => void }) {
  const expired = useSessionExpired()
  const login = useLogin()
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginInput>({ resolver: zodResolver(loginSchema) })

  const submit = handleSubmit((values) => {
    login.mutate(values, { onSuccess })
  })

  return (
    <form onSubmit={(e) => void submit(e)} noValidate className="flex flex-col gap-5">
      {expired && !login.isError && (
        <p
          role="status"
          className="rounded-lg border border-border bg-elevated/40 p-3 text-sm text-muted"
        >
          Your session has expired. Please sign in again.
        </p>
      )}

      <div className="flex flex-col gap-1.5">
        <label htmlFor="email" className="text-sm font-medium text-foreground">
          Email
        </label>
        <Input
          id="email"
          type="email"
          autoComplete="username"
          placeholder="you@example.com"
          aria-invalid={errors.email ? true : undefined}
          aria-describedby={errors.email ? 'email-error' : undefined}
          {...register('email')}
        />
        {errors.email && (
          <p id="email-error" role="alert" className="text-xs text-danger">
            {errors.email.message}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-1.5">
        <label htmlFor="password" className="text-sm font-medium text-foreground">
          Password
        </label>
        <Input
          id="password"
          type="password"
          autoComplete="current-password"
          aria-invalid={errors.password ? true : undefined}
          aria-describedby={errors.password ? 'password-error' : undefined}
          {...register('password')}
        />
        {errors.password && (
          <p id="password-error" role="alert" className="text-xs text-danger">
            {errors.password.message}
          </p>
        )}
      </div>

      {login.isError && (
        <p role="alert" className="text-sm text-danger">
          {errorMessage(login.error)}
        </p>
      )}

      <Button type="submit" disabled={login.isPending} className="w-full">
        {login.isPending ? 'Signing in…' : 'Sign in'}
      </Button>
    </form>
  )
}
