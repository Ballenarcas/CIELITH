import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setCsrfToken } from '@/api/client'
import { aiSettings, chatApproval, conversation, fakeApi, json, message } from '@/test/fakeApi'
import { renderApp } from '@/test/renderApp'

/** The room: how loud it is, and what the voice of the device was asked to say. */
const room = { level: 0, said: [] as string[], speaking: false }
const track = { stop: vi.fn(), onended: null as (() => void) | null }

const LOCAL = { lang: 'en-GB', localService: true, default: true, name: 'Local' }
const REMOTE = { lang: 'en-US', localService: false, default: true, name: 'Remote' }

function browser({ voices = [REMOTE, LOCAL], refusal = '' } = {}) {
  Object.assign(room, { level: 0, said: [], speaking: false })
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
  vi.stubGlobal(
    'SpeechSynthesisUtterance',
    class {
      voice: { name: string } | null = null
      text: string
      constructor(text: string) {
        this.text = text
      }
    },
  )
  vi.stubGlobal('speechSynthesis', {
    getVoices: () => voices,
    get speaking() {
      return room.speaking
    },
    pending: false,
    speak: (words: { text: string; voice: { name: string } | null }) => {
      if (!words.text) return
      room.said.push(`${words.voice?.name}: ${words.text}`)
      room.speaking = true
    },
    cancel: () => {
      room.speaking = false
    },
  })
}

const seconds = (count: number) => act(() => vi.advanceTimersByTimeAsync(count * 1000))

/** Somebody speaks for a second and then there is silence. */
async function say() {
  room.level = 0.2
  await seconds(1)
  room.level = 0
  await seconds(1.5)
}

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
      reply: ['Two **tasks**. See [this](https://x.test', '/a). ', 'Bye'],
    })
    await say()

    await waitFor(() => expect(api.sent('POST', '/conversations')).toHaveLength(2))
    expect(api.sent('POST', '/conversations').at(-1)?.body).toEqual({
      content: 'What tasks are due?',
      spoken: true,
    })
    // Sentence by sentence, without the marks, and never with a voice of the network.
    await waitFor(() =>
      expect(room.said).toEqual(['Local: Two tasks.', 'Local: See this.', 'Local: Bye']),
    )
    expect(status()).toMatch(/^Speak or touch/)

    room.speaking = false
    await seconds(0.2)
    expect(status()).toMatch(/^Listening\. /)

    // The conversation was created with the first sentence, and it goes on in it.
    await say()
    await waitFor(() => expect(api.sent('POST', '/conversations')).toHaveLength(3))
    await userEvent.click(screen.getByRole('button', { name: 'End' }))
    expect(track.stop).toHaveBeenCalled()
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeInTheDocument()
  })

  it('stops the voice when the owner speaks over it, but not because of its own echo', async () => {
    browser()
    const { api } = await start({ reply: ['A long answer.'] })
    await say()
    await waitFor(() => expect(room.said).toHaveLength(1))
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
    await waitFor(() => expect(room.said).toHaveLength(1))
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

  it('only writes the answer, and says so, without a voice on the device', async () => {
    browser({ voices: [REMOTE] })
    await start({ reply: ['Hello.'] })
    await say()
    expect(await screen.findByText(/has no voice for that language/)).toBeInTheDocument()
    await waitFor(() => expect(status()).toMatch(/^Listening\. /))
    expect(room.said).toEqual([])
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
      room.speaking = false
      await seconds(55)
    }
    expect(screen.getByRole('alert')).toHaveTextContent('after 15 minutes')
    expect(api.sent('POST', '/ai/transcriptions').length).toBeLessThanOrEqual(16)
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
