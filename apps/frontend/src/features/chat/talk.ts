import { ApiError } from '@/api/client'
import { transcribe } from '@/features/ai/api'

import { microphoneError, toSamples } from './microphone'
import { createReader, type Reader } from './speech'

export type TalkPhase = 'starting' | 'listening' | 'hearing' | 'thinking' | 'speaking'

export interface TalkOptions {
  /** The longest sentence, in seconds. */
  maxSeconds: number
  /** Send what was said. `onText` gets the answer as it is written. False: it was not sent. */
  ask: (text: string, onText: (piece: string) => void) => Promise<boolean>
  /** Stop writing the answer in progress. */
  cancel: () => void
  onPhase: (phase: TalkPhase) => void
  /** The server could not read the answer aloud, so it is only written. */
  onNoVoice: () => void
  onHeard: () => void
  /** Once. `problem` says why, unless the owner ended it or the page already shows it. */
  onEnd: (problem: string | null) => void
}

const TICK_MS = 50
/** A noise shorter than this is not somebody starting to speak. */
const START_MS = 200
/** Over the voice it takes a little longer, because its echo reaches the microphone. */
const INTERRUPT_MS = 300
/** The silence that ends what somebody says. */
const PAUSE_MS = 900
/** A shorter one: what was said until then is turned into text while the pause goes on. */
const CUT_MS = 400
/** Each piece is a request to the server, so a slow speaker does not use them all up. */
const MAX_PIECES = 3
/** Kept from before the first loud moment, so the first word is whole. */
const BEFORE_SECONDS = 0.4
/** The first moment of an answer only measures how loud the voice comes back. */
const ECHO_MS = 1_000
const IDLE_MS = 60_000
/** Whatever is heard, so a television left on cannot spend for hours. */
const SESSION_MS = 15 * 60_000

/**
 * A conversation without hands: a silence ends the sentence, it is sent, and the answer is
 * read aloud. Speaking or touching the screen stops the voice. Nothing here can approve.
 *
 * shortcut: loudness decides what is speech, use a speech detector if noisy rooms confuse it.
 */
export function startTalk(options: TalkOptions): { end: () => void } {
  const { maxSeconds, ask, cancel, onEnd } = options
  let phase: TalkPhase = 'starting'
  let ended = false
  let stream: MediaStream | undefined
  let timer: ReturnType<typeof setInterval> | undefined
  let screen: WakeLockSentinel | undefined
  let recorder: MediaRecorder | undefined
  let recordingSince = 0
  /** What has been said so far, piece by piece. */
  let pieces: ReturnType<typeof transcribe>[] = []
  let unsent = false // something was said after the last piece

  const startedAt = Date.now()
  let quietSince = 0
  let loudSince = 0
  let lastLoud = 0
  let floor = Infinity // the noise of the room
  let echo = 0 // the loudest that the voice comes back
  let voiceSince = 0

  /** The answer being read or written. Another one replaces it when the owner interrupts. */
  let current: { reader: Reader; done: boolean } | null = null
  let turn: Promise<boolean> | null = null

  // Created before anything is awaited: browsers allow sound only right after a touch.
  const audio = new AudioContext()
  const analyser = audio.createAnalyser()
  const wave = new Float32Array(analyser.fftSize)

  const setPhase = (next: TalkPhase) => {
    phase = next
    loudSince = 0
    options.onPhase(next)
  }

  const loudness = () => {
    analyser.getFloatTimeDomainData(wave)
    return Math.sqrt(wave.reduce((sum, value) => sum + value * value, 0) / wave.length)
  }

  const end = (problem: string | null = null) => {
    if (ended) return
    ended = true
    clearInterval(timer)
    document.removeEventListener('visibilitychange', onHidden)
    document.removeEventListener('pointerdown', onTouch)
    current?.reader.stop()
    if (recorder?.state === 'recording') recorder.stop()
    stream?.getTracks().forEach((track) => track.stop())
    void audio.close()
    void screen?.release()
    onEnd(problem)
  }

  /** Start a recording and drop the one in progress. */
  const record = () => {
    if (!stream) return
    if (recorder?.state === 'recording') recorder.stop()
    recorder = new MediaRecorder(stream)
    recorder.start()
    recordingSince = Date.now()
  }

  const recorded = () =>
    new Promise<Blob>((resolve) => {
      const parts: Blob[] = []
      if (!recorder) return
      recorder.ondataavailable = (event) => parts.push(event.data)
      recorder.onstop = () => resolve(new Blob(parts))
      recorder.stop()
    })

  const listen = () => {
    current = null
    record()
    quietSince = Date.now()
    setPhase('listening')
  }

  /** Turn into text what was said until now, and go on recording. */
  const cut = () => {
    const from = pieces.length ? 0 : (loudSince - recordingSince) / 1000 - BEFORE_SECONDS
    const piece = recorded()
      .then((sound) => toSamples(sound, maxSeconds, from))
      .then(transcribe)
      .finally(options.onHeard)
    piece.catch(() => undefined) // `answer` tells the owner
    pieces.push(piece)
    unsent = false
    record()
  }

  const answer = async () => {
    const heard = await Promise.all(pieces)
    if (ended) return
    const said = heard
      .map((piece) => piece.text)
      .join(' ')
      .trim()
    if (!said) {
      listen()
      return
    }
    if (turn) {
      cancel()
      await turn
    }
    const mine = {
      reader: createReader(
        audio,
        heard.find((piece) => piece.language)?.language ?? '',
        options.onNoVoice,
      ),
      done: false,
    }
    current = mine
    let answered = false
    turn = ask(said, (piece) => {
      answered = true
      if (current === mine) mine.reader.add(piece)
    })
    const sent = await turn
    turn = null
    if (ended || current !== mine) return
    if (!sent) end('What you said could not be sent.')
    else if (!answered) end()
    else {
      mine.done = true
      mine.reader.finish()
    }
  }

  const finishSentence = () => {
    if (unsent) cut()
    setPhase('thinking')
    answer().catch((error: unknown) =>
      end(
        error instanceof ApiError
          ? error.message
          : 'What you said could not be turned into text. Try again.',
      ),
    )
  }

  const hear = (since: number) => {
    setPhase('hearing')
    loudSince = since
    lastLoud = Date.now()
    pieces = []
    unsent = true
  }

  const tick = () => {
    const now = Date.now()
    if (now - startedAt > SESSION_MS) {
      end('Talking ended by itself after 15 minutes.')
      return
    }
    const level = loudness()
    floor = Math.min(level, Math.max(floor, 0.003) * 1.02) // it follows a room that gets louder
    const loud = level > Math.max(0.01, floor * 3)

    if (phase === 'listening') {
      if (!loud) loudSince = 0
      else loudSince ||= now
      if (loudSince && now - loudSince >= START_MS) hear(loudSince)
      else if (now - quietSince > IDLE_MS) end('Talking ended because nobody spoke for a minute.')
    } else if (phase === 'hearing') {
      if (loud) {
        lastLoud = now
        unsent = true
      }
      const quiet = now - lastLoud
      if (quiet > PAUSE_MS || now - loudSince > maxSeconds * 1000) finishSentence()
      else if (quiet > CUT_MS && unsent && pieces.length < MAX_PIECES) cut()
    } else if (phase === 'thinking') {
      if (current?.reader.isSounding()) {
        record()
        echo = 0
        voiceSince = now
        setPhase('speaking')
      } else if (current?.done && !current.reader.isBusy()) listen()
    } else if (phase === 'speaking') {
      if (current?.done && !current.reader.isBusy()) {
        listen()
        return
      }
      const over = level > Math.max(0.02, floor * 3, echo * 1.8)
      if (now - voiceSince < ECHO_MS || !over) {
        echo = Math.max(echo, level)
        loudSince = 0
        return
      }
      loudSince ||= now
      if (now - loudSince >= INTERRUPT_MS) {
        current?.reader.stop()
        current = null
        hear(loudSince)
      }
    }
  }

  // The microphone is never left on in a page that nobody sees.
  function onHidden() {
    if (document.hidden) end('Talking ended because CIELITH was no longer on the screen.')
  }

  function onTouch() {
    if (phase !== 'speaking') return
    current?.reader.stop()
    if (current?.done) listen()
    else setPhase('thinking') // the rest of the answer is still being written
  }

  const start = async () => {
    stream = await navigator.mediaDevices.getUserMedia({
      // "all" also takes out the voice of the device, where the browser can.
      audio: { channelCount: 1, echoCancellation: 'all' },
    })
    if (ended) {
      stream.getTracks().forEach((track) => track.stop())
      return
    }
    // A phone call takes the microphone away.
    stream.getTracks().forEach((track) => {
      track.onended = () => end('The microphone was turned off.')
    })
    audio.createMediaStreamSource(stream).connect(analyser)
    void audio.resume()
    document.addEventListener('visibilitychange', onHidden)
    document.addEventListener('pointerdown', onTouch)
    timer = setInterval(tick, TICK_MS)
    listen()
    // Without hands nobody touches the screen, and turning off would end it. Not vital.
    const lock = await navigator.wakeLock?.request('screen').catch(() => undefined)
    if (ended) void lock?.release()
    else screen = lock
  }

  options.onPhase(phase)
  start().catch((error: unknown) => end(microphoneError(error)))
  return { end: () => end() }
}
