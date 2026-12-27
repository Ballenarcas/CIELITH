import { z } from 'zod'

import { apiFetch, ApiError, setCsrfToken } from '@/api/client'

const userSettingsSchema = z.object({
  timezone: z.string(),
  locale: z.string(),
  /** Local times as HH:MM; both null when quiet hours are off. */
  quiet_start: z.string().nullable(),
  quiet_end: z.string().nullable(),
  /** Local time of the daily briefing; null when it is off. */
  briefing_at: z.string().nullable(),
  /** Minutes before an event of the calendar; null when it is off. */
  event_notice_minutes: z.number().nullable(),
})

export type UserSettings = z.infer<typeof userSettingsSchema>

const authStateSchema = z.object({
  user: z.object({ id: z.string(), email: z.string(), display_name: z.string() }),
  settings: userSettingsSchema,
  csrf_token: z.string(),
})

export type AuthState = z.infer<typeof authStateSchema>

export const loginSchema = z.object({
  email: z.string().trim().min(1, 'Enter your email.').email('Enter a valid email address.'),
  password: z.string().min(1, 'Enter your password.'),
})

export type LoginInput = z.infer<typeof loginSchema>

/** The same limits as the server. */
export const NEW_PASSWORD = { min: 12, max: 128 }

export const registerSchema = z.object({
  display_name: z.string().trim().min(1, 'Enter your name.').max(100, 'Name is too long.'),
  email: loginSchema.shape.email,
  password: z
    .string()
    .min(NEW_PASSWORD.min, `Use at least ${NEW_PASSWORD.min} characters.`)
    .max(NEW_PASSWORD.max, 'Password is too long.'),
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

export async function updateUserSettings(
  changes: Partial<Omit<UserSettings, 'locale'>>,
): Promise<UserSettings> {
  return userSettingsSchema.parse(
    await apiFetch<unknown>('/settings', { method: 'PATCH', body: JSON.stringify(changes) }),
  )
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

/** The other devices have to sign in again with the new one. */
export async function changePassword(passwords: { current: string; new: string }): Promise<void> {
  const init = { method: 'POST', body: JSON.stringify(passwords) }
  await apiFetch<void>('/auth/password', init)
}

export async function signOutOthers(): Promise<void> {
  await apiFetch<void>('/auth/sign-out-others', { method: 'POST' })
}

export async function logout(): Promise<void> {
  try {
    await apiFetch<void>('/auth/logout', { method: 'POST' })
  } finally {
    setCsrfToken(null)
  }
}
