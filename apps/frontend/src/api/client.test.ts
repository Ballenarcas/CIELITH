import { ApiError, apiFetch } from './client'

function mockFetch(response: Response | Error) {
  const fn = vi.fn(() =>
    response instanceof Error ? Promise.reject(response) : Promise.resolve(response),
  )
  vi.stubGlobal('fetch', fn)
  return fn
}

describe('apiFetch', () => {
  it('requests a relative URL and returns parsed JSON', async () => {
    const fetchMock = mockFetch(Response.json({ ok: true }))
    await expect(apiFetch('/health')).resolves.toEqual({ ok: true })
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/health', expect.anything())
  })

  it('throws ApiError using the backend error envelope', async () => {
    mockFetch(Response.json({ error: { code: 'x', message: 'Nope' } }, { status: 400 }))
    await expect(apiFetch('/x')).rejects.toMatchObject({ status: 400, message: 'Nope' })
  })

  it('throws ApiError with status 0 on network failure', async () => {
    mockFetch(new TypeError('failed'))
    await expect(apiFetch('/x')).rejects.toBeInstanceOf(ApiError)
  })
})
