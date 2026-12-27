import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import {
  aiSettings,
  chatApproval,
  conversation,
  fakeApi,
  json,
  message,
  serverError,
} from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

/** The room: how loud it is, and whether the voice sounds in it. */
const room = { level: 0, speaking: false, silence: () => {} }
const track = { stop: vi.fn(), onended: null as (() => void) | null }

function browser({ refusal = '' } = {}) {
  Object.assign(room, { level: 0, speaking: false })
  track.stop.mockClear()
  const getUserMedia = () =>
    refusal
      ? Promise.reject(new DOMException('no', refusal))
      : Promise.resolve({ getTracks: () => [track] })
  vi.stubGlobal(
    'navigator',
    Object.create(navigator, {
      mediaDevices: { value: { getUserMedia } },
      languages: { value: ['en-GB'] },
    }),
  )
  vi.stubGlobal(
    'AudioContext',
    class {
      createAnalyser = () => ({
        fftSize: 4,
        getFloatTimeDomainData: (wave: Float32Array) => wave.fill(room.level),
      })
      createMediaStreamSource = () => ({ connect: vi.fn() })
      decodeAudioData = (sound: ArrayBuffer) => Promise.resolve(sound)
      createBufferSource = () => {
        const source = {
          connect: vi.fn(),
          onended: () => {},
          start: () => {
            room.speaking = true
          },
          stop: () => {
            room.speaking = false
            source.onended()
          },
        }
        room.silence = source.stop
        return source
      }
      resume = () => Promise.resolve()
      close = () => Promise.resolve()
    },
  )
  vi.stubGlobal(
    'OfflineAudioContext',
    class {
      decodeAudioData = () => Promise.resolve({ getChannelData: () => new Float32Array(16_000) })
    },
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
}

const seconds = (count: number) => act(() => vi.advanceTimersByTimeAsync(count * 1000))

/** Somebody speaks for a second and then there is silence. */
async function say() {
  room.level = 0.2
  await seconds(1)
  room.level = 0
  await seconds(1.5)
}

/** What the server was asked to read. */
const read = (api: ReturnType<typeof fakeApi>) =>
  api.sent('POST', '/ai/speech').map((call) => call.body)
const sounds = () => waitFor(() => expect(room.speaking).toBe(true))

const talk = { name: 'Talk without hands' }
const status = () => screen.getByText(/^(Listening|Thinking|Speak or touch|Starting)/).textContent

async function start(seed: Parameters<typeof fakeApi>[0] = {}, path = '/assistant/new') {
  const api = fakeApi({ aiSettings: aiSettings({ dictation_enabled: true }), ...seed })
  const router = renderApp(path)
  await userEvent.click(await screen.findByRole('button', talk))
  await screen.findByText(/^Listening\. /)
  return { api, router }
}

beforeEach(() => {
  // `shouldAdvanceTime` keeps the waits of the test library working.
  vi.useFakeTimers({ shouldAdvanceTime: true })
})
afterEach(() => {
  setCsrfToken(null)
  vi.useRealTimers()
})

describe('talking without hands', () => {
  it('sends a sentence after a silence, marked as spoken, and reads the answer aloud', async () => {
    browser()
    const { api } = await start({
      reply: ['Two **tasks**. See [this](https://x.test', '/a). Then', ' rest. ', 'Bye'],
    })
    await say()

    await waitFor(() => expect(api.sent('POST', '/conversations')).toHaveLength(2))
    expect(api.sent('POST', '/conversations').at(-1)?.body).toEqual({
      content: 'What tasks are due?',
      spoken: true,
    })
    // Sentence by sentence and without the marks, each one ready before its turn.
    await waitFor(() =>
      expect(read(api)).toEqual(
        ['Two tasks.', 'See this.', 'Then rest.', 'Bye'].map((text) => ({ text, language: 'en' })),
      ),
    )
    for (let sentence = 0; sentence < 4; sentence++) {
      await sounds()
      await seconds(0.1)
      expect(status()).toMatch(/^Speak or touch/)
      room.silence()
    }
    await seconds(0.2)
    expect(status()).toMatch(/^Listening\. /)

    // The conversation was created with the first sentence, and it goes on in it.
    await say()
    await waitFor(() => expect(api.sent('POST', '/conversations')).toHaveLength(3))
    await userEvent.click(screen.getByRole('button', { name: 'End' }))
    expect(track.stop).toHaveBeenCalled()
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeInTheDocument()
  })

  it('writes down what is said before the sentence ends, and sends it whole', async () => {
    browser()
    const texts = ['What do I have', 'to do today?']
    const api = fakeApi(
      { aiSettings: aiSettings({ dictation_enabled: true }), reply: ['Two tasks.'] },
      { 'POST /ai/transcriptions': () => json({ text: texts.shift(), language: 'en' }) },
    )
    renderApp('/assistant/new')
    await userEvent.click(await screen.findByRole('button', talk))
    await screen.findByText(/^Listening\. /)
    room.level = 0.2
    await seconds(1)
    room.level = 0
    await seconds(0.6) // a pause to breathe
    expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(1)
    expect(status()).toMatch(/A pause sends it/)
    await say()
    await waitFor(() => expect(api.sent('POST', '/conversations')).toHaveLength(2))
    expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(2)
    expect(api.sent('POST', '/conversations').at(-1)?.body).toEqual({
      content: 'What do I have to do today?',
      spoken: true,
    })
  })

  it('stops the voice when the owner speaks over it, but not because of its own echo', async () => {
    browser()
    const { api } = await start({ reply: ['A long answer.'] })
    await say()
    await sounds()
    await seconds(0.2)

    room.level = 0.1 // the voice, coming back through the microphone
    await seconds(3)
    expect(room.speaking).toBe(true)

    room.level = 0.4
    await seconds(0.5)
    expect(room.speaking).toBe(false)
    expect(status()).toMatch(/A pause sends it/)
    room.level = 0
    await seconds(1.5)
    await waitFor(() => expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(2))
  })

  it('stops the voice at a touch and listens again', async () => {
    browser()
    await start({ reply: ['A long answer.'] })
    await say()
    await sounds()
    await seconds(0.2)
    await userEvent.click(document.body)
    expect(room.speaking).toBe(false)
    expect(status()).toMatch(/^Listening\. /)
  })

  it('ignores a short noise and what has no words', async () => {
    browser()
    const api = fakeApi(
      { aiSettings: aiSettings({ dictation_enabled: true }) },
      { 'POST /ai/transcriptions': () => json({ text: '', language: '' }) },
    )
    renderApp('/assistant/new')
    await userEvent.click(await screen.findByRole('button', talk))
    await screen.findByText(/^Listening\. /)
    room.level = 0.3
    await seconds(0.1)
    room.level = 0
    await seconds(3)
    expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(0)

    await say()
    await waitFor(() => expect(api.sent('POST', '/ai/transcriptions')).toHaveLength(1))
    await waitFor(() => expect(status()).toMatch(/^Listening\. /))
    expect(api.sent('POST', '/conversations')).toHaveLength(0)
  })

  it('only writes the answer, and says so, when the server has no voice', async () => {
    browser()
    const api = fakeApi(
      { aiSettings: aiSettings({ dictation_enabled: true }), reply: ['Hello. ', 'Bye.'] },
      { 'POST /ai/speech': serverError },
    )
    renderApp('/assistant/new')
    await userEvent.click(await screen.findByRole('button', talk))
    await screen.findByText(/^Listening\. /)
    await say()
    expect(await screen.findByText(/voice of the server does not work/)).toBeInTheDocument()
    await waitFor(() => expect(status()).toMatch(/^Listening\. /))
    expect(read(api)).toHaveLength(1)
    expect(room.speaking).toBe(false)
  })

  it('reads a long text in pieces that the server accepts', async () => {
    browser()
    const { api } = await start({ reply: ['word '.repeat(200)] })
    await say()
    await waitFor(() => expect(read(api)).toHaveLength(2))
    const pieces = read(api).map((body) => (body as { text: string }).text)
    expect(pieces.every((text) => text.length <= 600)).toBe(true)
    expect(pieces.join(' ')).toBe('word '.repeat(200).trim())
  })

  it.each([
    ['nobody speaks for a minute', () => seconds(61), /nobody spoke for a minute/],
    [
      'nobody sees the page',
      () => {
        vi.spyOn(document, 'hidden', 'get').mockReturnValueOnce(true)
        act(() => void document.dispatchEvent(new Event('visibilitychange')))
      },
      /no longer on the screen/,
    ],
    [
      'a call takes the microphone',
      () => act(() => track.onended?.()),
      /microphone was turned off/,
    ],
  ])('ends by itself when %s', async (_name, happen, message) => {
    browser()
    await start()
    await happen()
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(track.stop).toHaveBeenCalled()
    expect(screen.getByRole('button', talk)).toBeEnabled()
  })

  it('ends after 15 minutes however much is heard', async () => {
    browser()
    const { api } = await start({ reply: ['Yes.'] })
    for (let minute = 0; minute < 16 && screen.queryByText('End'); minute++) {
      await say()
      await sounds()
      room.silence()
      await seconds(55)
    }
    expect(screen.getByRole('alert')).toHaveTextContent('after 15 minutes')
    expect(api.sent('POST', '/ai/transcriptions').length).toBeLessThanOrEqual(16)
  })

  it('starts from the home page, once', async () => {
    browser()
    fakeApi({ aiSettings: aiSettings({ dictation_enabled: true }) })
    const router = renderApp('/')
    await userEvent.click(await screen.findByRole('button', { name: 'Talk' }))
    await screen.findByText(/^Listening\. /)
    await userEvent.click(screen.getByRole('button', { name: 'End' }))
    await act(() => router.navigate('/'))
    await act(() => router.navigate(-1))
    expect(await screen.findByRole('button', talk)).toBeEnabled()
    expect(screen.queryByText(/^(Listening|Starting)/)).not.toBeInTheDocument()
  })

  it('ends when another conversation is opened', async () => {
    browser()
    const other = conversation({ title: 'Other' })
    const { router } = await start({ conversations: [other] })
    await act(() => router.navigate(`/assistant/${other.id}`))
    await waitFor(() => expect(screen.queryByText('End')).not.toBeInTheDocument())
    expect(track.stop).toHaveBeenCalled()
  })

  it('explains a refused microphone', async () => {
    browser({ refusal: 'NotAllowedError' })
    fakeApi({ aiSettings: aiSettings({ dictation_enabled: true }) })
    renderApp('/assistant/new')
    await userEvent.click(await screen.findByRole('button', talk))
    expect(await screen.findByRole('alert')).toHaveTextContent(/may not use the microphone/)
  })

  it('says that a change was asked by voice', async () => {
    const c = conversation()
    fakeApi({
      conversations: [c],
      messages: [message({ conversation_id: c.id, content: 'Delete it' })],
      approvals: [chatApproval({ conversation_id: c.id, provenance: 'calendar+voice' })],
    })
    renderApp(`/assistant/${c.id}`)
    const messages = await screen.findByRole('list', { name: 'Messages' })
    expect(
      await within(messages).findByText(/Asked by voice, after reading your calendar/),
    ).toBeInTheDocument()
  })
})
