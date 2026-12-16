import { useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'

import { Brand } from '@/components/ui/Brand'
import { LoginForm } from '@/features/auth/LoginForm'
import { RegisterForm } from '@/features/auth/RegisterForm'
import { useCurrentUser, useRegistrationOpen } from '@/features/auth/useAuth'

function destination(state: unknown): string {
  const from = (state as { from?: unknown } | null)?.from
  // Only same-app absolute paths; never an external URL.
  return typeof from === 'string' && from.startsWith('/') && !from.startsWith('//') ? from : '/'
}

export function LoginPage() {
  const { data, isPending } = useCurrentUser()
  const location = useLocation()
  const navigate = useNavigate()
  const target = destination(location.state)
  const registrationOpen = useRegistrationOpen()
  const [creating, setCreating] = useState(false)
  const done = () => void navigate(target, { replace: true })

  if (!isPending && data) return <Navigate to={target} replace />

  return (
    <div className="grid min-h-screen place-items-center px-4 py-10 sm:px-6">
      <main className="w-full max-w-[26rem]">
        <div className="mb-8 flex justify-center">
          <Brand />
        </div>

        <div className="liquid-glass rounded-2xl p-6 sm:p-8">
          <div className="mb-6 space-y-1">
            <h1 className="text-xl font-medium tracking-tight text-foreground">
              {creating ? 'Create account' : 'Sign in'}
            </h1>
            <p className="text-sm text-muted">
              {creating
                ? 'You need the registration code of this server'
                : 'Sign in to your private workspace'}
            </p>
          </div>
          {creating ? <RegisterForm onSuccess={done} /> : <LoginForm onSuccess={done} />}
          {registrationOpen && (
            <button
              type="button"
              onClick={() => setCreating(!creating)}
              className="mt-5 w-full text-center text-sm text-muted underline-offset-4 hover:text-foreground hover:underline"
            >
              {creating ? 'I already have an account' : 'Create an account'}
            </button>
          )}
        </div>

        <p className="mt-6 text-center text-xs text-subtle">Private workspace · Secure session</p>
      </main>
    </div>
  )
}
