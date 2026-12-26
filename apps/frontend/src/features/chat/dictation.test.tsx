import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { aiSettings, fakeApi, json } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

const track = { stop: vi.fn() }

/** A browser with a microphone. `heard` are the samples its recording decodes to. */
function microphone({ heard = [0, 1, -1], refusal = '' } = {}) {
  track.stop.mockClear()
  const getUserMedia = vi.fn(() =>
    refusal
      ? Promise.reject(new DOMException('no', refusal))
      : Promise.resolve({ getTracks: () => [track] }),
  )
  vi.stubGlobal(
    'navigator',
    Object.create(navigator, { mediaDevices: { value: { getUserMedia } } }),
  )
  vi.stubGlobal(
    'MediaRecorder',
    class {
      state = 'inactive'
      ondataavailable?: (event: { data: Blob }) => void
      onstop?: () => void
      start() {
        this.state = 'recording'
      }
      stop() {
        this.state = 'inactive'
        this.ondataavailable?.({ data: new Blob(['audio']) })
        this.onstop?.()
      }
    },
  )
  vi.stubGlobal(
    'OfflineAudioContext',
    class {
      decodeAudioData = () => Promise.resolve({ getChannelData: () => Float32Array.from(heard) })
    },
  )
  return getUserMedia
}

const on = () => aiSettings({ dictation_enabled: true })
const dictate = () => screen.findByRole('button', { name: 'Dictate' })
const stop = () => screen.findByRole('button', { name: 'Stop recording' })
const composer = () => screen.findByRole('textbox', { name: 'Message' })

afterEach(() => {
  setCsrfToken(null)
})

describe('dictation', () => {
  it('adds what was said to the message and does not send it', async () => {
    microphone()
    const api = fakeApi({ aiSettings: on() })
    renderApp('/assistant/new')
    await userEvent.type(await composer(), 'Hello.')

    await userEvent.click(await dictate())
    await stop()
    // Enter must not send half a message while the rest is being said.
    await userEvent.type(await composer(), '{Enter}')
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    await userEvent.click(await stop())

    await waitFor(async () => expect(await composer()).toHaveValue('Hello. What tasks are due?'))
    expect(await composer()).toHaveFocus()
    expect(track.stop).toHaveBeenCalled()
    const [sent] = api.sent('POST', '/ai/transcriptions')
    expect(sent?.body).toEqual(Int16Array.of(0, 32767, -32767))
    expect(sent?.csrf).toBe('csrf-1')
    expect(api.sent('POST', '/conversations')).toHaveLength(0)
  })

  it('stops by itself at the longest recording the server takes', async () => {
    microphone()
    const settings = on()
    const api = fakeApi({
      aiSettings: { ...settings, limits: { ...settings.limits, max_dictation_seconds: 1 } },
    })
    renderApp('/assistant/new')
    await userEvent.click(await dictate())
    await waitFor(async () => expect(await composer()).toHaveValue('What tasks are due?'))
    expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(1)
  })

  it.each([
    ['permission is denied', { refusal: 'NotAllowedError' }, /may not use the microphone/],
    ['there is no microphone', { refusal: 'NotFoundError' }, /No microphone was found/],
  ])('explains why it did not start when %s', async (_name, browser, message) => {
    microphone(browser)
    fakeApi({ aiSettings: on() })
    renderApp('/assistant/new')
    await userEvent.click(await dictate())
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(await dictate()).toBeEnabled()
  })

  it.each([
    ['nothing was said', () => json({ text: '', language: '' }), /Nothing was heard/],
    [
      'the server refuses',
      () => json({ error: { code: 'budget_exceeded', message: 'Budget reached.' } }, 402),
      /Budget reached/,
    ],
  ])('keeps the message and says so when %s', async (_name, answer, message) => {
    microphone()
    fakeApi({ aiSettings: on() }, { 'POST /ai/transcriptions': answer })
    renderApp('/assistant/new')
    await userEvent.type(await composer(), 'Hello')
    await userEvent.click(await dictate())
    await userEvent.click(await stop())
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(await composer()).toHaveValue('Hello')
  })

  it('turns the microphone off and drops the recording when you leave', async () => {
    microphone()
    const api = fakeApi({ aiSettings: on() })
    const router = renderApp('/assistant/new')
    await userEvent.click(await dictate())
    await stop()
    await act(() => router.navigate('/settings'))
    await screen.findByRole('heading', { name: 'Voice' })
    expect(track.stop).toHaveBeenCalled()
    expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(0)
  })

  it.each([
    ['it is off', aiSettings(), true],
    [
      'the server has no key',
      aiSettings({ dictation_enabled: true, dictation_available: false }),
      true,
    ],
    ['the browser cannot record', on(), false],
  ])('shows no microphone when %s', async (_name, settings, records) => {
    if (records) microphone()
    fakeApi({ aiSettings: settings })
    renderApp('/assistant/new')
    await screen.findByRole('button', { name: /^Model: / })
    expect(screen.queryByRole('button', { name: 'Dictate' })).not.toBeInTheDocument()
  })

  it('is turned on and off in Settings, which says where the recording goes', async () => {
    microphone()
    const api = fakeApi()
    renderApp('/settings')
    await userEvent.click(await screen.findByRole('button', { name: 'Turn on voice' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Turn off voice' }))
    await screen.findByRole('button', { name: 'Turn on voice' })
    expect(api.sent('PATCH', '/ai/settings').map((call) => call.body)).toEqual([
      { dictation_enabled: true },
      { dictation_enabled: false },
    ])
    expect(screen.getByText(/goes to OpenAI/)).toHaveTextContent('$0.0045 a minute')
  })

  it('has its own model for talking', async () => {
    const api = fakeApi({ aiSettings: on() })
    renderApp('/settings')
    const model = await screen.findByLabelText('Model that answers when you talk')
    const small = within(model).getByRole<HTMLOptionElement>('option', { name: /Luna/ })
    await userEvent.selectOptions(model, small)
    await waitFor(() => expect(model).toHaveValue(small.value))
    await userEvent.selectOptions(model, 'The one of the chat')
    await waitFor(() => expect(model).toHaveValue(''))
    const [provider, id] = small.value.split('/')
    expect(api.sent('PATCH', '/ai/settings').map((call) => call.body)).toEqual([
      { talk_provider: provider, talk_model: id },
      { talk_provider: null, talk_model: null },
    ])
  })

  it('saves how words sound', async () => {
    const api = fakeApi({ aiSettings: on() })
    renderApp('/settings')
    const save = await screen.findByRole('button', { name: 'Save pronunciation' })
    expect(save).toBeDisabled()
    await userEvent.type(screen.getByRole('textbox', { name: 'Pronunciation' }), 'Kai = かい ')
    await userEvent.click(save)
    await waitFor(() =>
      expect(api.sent('PATCH', '/ai/settings').map((call) => call.body)).toEqual([
        { pronunciation: 'Kai = かい' },
      ]),
    )
  })

  it('names the missing key in Settings and offers nothing to turn on', async () => {
    fakeApi({ aiSettings: aiSettings({ dictation_available: false }) })
    renderApp('/settings')
    expect(await screen.findByText(/it needs OPENAI_API_KEY/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /voice/ })).not.toBeInTheDocument()
  })
})
