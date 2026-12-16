import { env } from '@/lib/env'

export class ApiError extends Error {
  readonly status: number
  readonly code: string | undefined

  constructor(message: string, status: number, code?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string }
}

// The CSRF token lives in memory only (never localStorage). It is re-obtained
// from /auth/me after a page reload.
let csrfToken: string | null = null
export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

// Called when an authenticated request is rejected (expired/revoked session).
let unauthorizedHandler: (() => void) | null = null
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler
}

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

async function request(path: string, init?: RequestInit): Promise<Response> {
  const method = (init?.method ?? 'GET').toUpperCase()
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (init?.body !== undefined) headers['Content-Type'] = 'application/json'
  if (!SAFE_METHODS.has(method) && csrfToken) headers['X-CSRF-Token'] = csrfToken

  let response: Response
  try {
    response = await fetch(`${env.VITE_API_BASE_URL}${path}`, {
      ...init,
      credentials: 'same-origin',
      headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) },
    })
  } catch (error) {
    // A deliberate abort is not a network failure; let the caller see it as such.
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError('Unable to reach the server.', 0)
  }

  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null)
    const envelope = (body as ErrorEnvelope | null)?.error
    if (response.status === 401 && envelope?.code === 'not_authenticated') unauthorizedHandler?.()
    throw new ApiError(envelope?.message ?? response.statusText, response.status, envelope?.code)
  }
  return response
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (response.status === 204) return undefined as T
  return (await response.json().catch(() => null)) as T
}

/** For server-sent event endpoints: the raw response, with the same auth and errors. */
export async function apiStream(path: string, init?: RequestInit): Promise<Response> {
  return request(path, { ...init, headers: { Accept: 'text/event-stream', ...init?.headers } })
}
