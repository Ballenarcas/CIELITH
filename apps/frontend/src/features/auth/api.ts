import { z } from 'zod'

import { apiFetch, ApiError, setCsrfToken } from '@/api/client'

const authStateSchema = z.object({
  user: z.object({ id: z.string(), email: z.string(), display_name: z.string() }),
  settings: z.object({ timezone: z.string(), locale: z.string() }),
  csrf_token: z.string(),
})

export type AuthState = z.infer<typeof authStateSchema>

export const loginSchema = z.object({
  email: z.string().trim().min(1, 'Enter your email.').email('Enter a valid email address.'),
  password: z.string().min(1, 'Enter your password.'),
})

export type LoginInput = z.infer<typeof loginSchema>

export const registerSchema = z.object({
  display_name: z.string().trim().min(1, 'Enter your name.').max(100, 'Name is too long.'),
  email: loginSchema.shape.email,
  password: z.string().min(12, 'Use at least 12 characters.').max(128, 'Password is too long.'),
  code: z.string().trim().min(1, 'Enter the registration code.'),
})

export type RegisterInput = z.infer<typeof registerSchema>

const registrationSchema = z.object({ open: z.boolean() })

export async function fetchRegistrationOpen(): Promise<boolean> {
  return registrationSchema.parse(await apiFetch<unknown>('/auth/registration')).open
}

export async function registerAccount(input: RegisterInput): Promise<AuthState> {
  return accept(
    await apiFetch<unknown>('/auth/register', { method: 'POST', body: JSON.stringify(input) }),
  )
}

function accept(data: unknown): AuthState {
  const state = authStateSchema.parse(data)
  setCsrfToken(state.csrf_token)
  return state
}

/** Resolves to null when there is no valid session. */
export async function fetchMe(): Promise<AuthState | null> {
  try {
    return accept(await apiFetch<unknown>('/auth/me'))
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      setCsrfToken(null)
      return null
    }
    throw error
  }
}

export async function login(input: LoginInput): Promise<AuthState> {
  return accept(
    await apiFetch<unknown>('/auth/login', { method: 'POST', body: JSON.stringify(input) }),
  )
}

export async function logout(): Promise<void> {
  try {
    await apiFetch<void>('/auth/logout', { method: 'POST' })
  } finally {
    setCsrfToken(null)
  }
}
