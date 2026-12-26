/** Reads an answer aloud, with the voice of the server, while it is still being written. */

import { speech } from '@/features/ai/api'

/** The longest text that the server reads at once. */
const MAX_LENGTH = 600

/** What a voice would spell out, or read as noise. */
function speakable(text: string): string {
  return text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1') // a link: its text
    .replace(/https?:\/\/\S+/g, '')
    .replace(/[*_`#>|~]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

export interface Reader {
  add: (text: string) => void
  /** Nothing more comes: read what is left. */
  finish: () => void
  stop: () => void
  /** Something is still to be heard. */
  isBusy: () => boolean
  /** It can be heard now. */
  isSounding: () => boolean
}

/** `onFail`: the server could not read it, so the rest of the answer is only written. */
export function createReader(audio: AudioContext, language: string, onFail: () => void): Reader {
  const stopped = new AbortController()
  let rest = ''
  let waiting = 0
  let source: AudioBufferSourceNode | undefined
  let made: Promise<unknown> = Promise.resolve()
  let heard: Promise<unknown> = Promise.resolve()

  const stop = () => {
    stopped.abort()
    source?.stop()
  }

  const fail = () => {
    if (stopped.signal.aborted) return
    stop()
    onFail()
  }

  const make = async (words: string) => {
    stopped.signal.throwIfAborted()
    return audio.decodeAudioData(await speech(words, language, stopped.signal))
  }

  const play = (sound: AudioBuffer) =>
    new Promise<void>((resolve) => {
      if (stopped.signal.aborted) return resolve()
      source = audio.createBufferSource()
      source.buffer = sound
      source.connect(audio.destination)
      source.onended = () => {
        source = undefined
        resolve()
      }
      source.start()
    })

  // One is made while the one before is heard, always in order.
  const say = (words: string) => {
    waiting++
    const sound = made.then(() => make(words))
    sound.catch(fail)
    made = sound.catch(() => undefined)
    heard = Promise.all([sound, heard])
      .then(([ready]) => play(ready))
      .catch(() => undefined)
      .finally(() => waiting--)
  }

  const read = (text: string) => {
    for (const [piece] of speakable(text).matchAll(new RegExp(`.{1,${MAX_LENGTH}}(?:\\s|$)`, 'g')))
      if (/[\p{L}\p{N}]/u.test(piece)) say(piece.trim())
  }

  return {
    add(text) {
      rest += text
      // Whole sentences, so the voice does not pause in the middle of one, and one by one, so
      // the first is heard as soon as it can be.
      for (;;) {
        const whole = /^[\s\S]*?(?:[.!?…:;]["'»”)\]*_]*\s|\n)/.exec(rest)?.[0]
        if (!whole) return
        rest = rest.slice(whole.length)
        read(whole)
      }
    },
    finish() {
      read(rest)
      rest = ''
    },
    stop,
    isBusy: () => waiting > 0 && !stopped.signal.aborted,
    isSounding: () => source !== undefined && !stopped.signal.aborted,
  }
}
