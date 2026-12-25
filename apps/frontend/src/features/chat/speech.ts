/** Reads an answer aloud, with a voice of the device, while it is still being written. */

/** What a voice would spell out, or read as noise. */
function speakable(text: string): string {
  return text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1') // a link: its text
    .replace(/https?:\/\/\S+/g, '')
    .replace(/[*_`#>|~]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/** The language of a code, such as "es" for "spa" or "es_ES". */
function baseLanguage(code: string): string {
  try {
    return new Intl.Locale(code.replace('_', '-')).language
  } catch {
    return ''
  }
}

/** Only voices installed on the device: the others send the text to their maker. */
function localVoice(language: string): SpeechSynthesisVoice | undefined {
  const wanted = baseLanguage(language || navigator.language)
  const voices = speechSynthesis
    .getVoices()
    .filter((voice) => voice.localService && baseLanguage(voice.lang) === wanted)
  const accent = navigator.languages.find((code) => baseLanguage(code) === wanted)
  return (
    voices.find((voice) => voice.lang.replace('_', '-') === accent) ??
    voices.find((voice) => voice.default) ??
    voices[0]
  )
}

export interface Reader {
  hasVoice: boolean
  add: (text: string) => void
  /** Nothing more comes: read what is left. */
  finish: () => void
  stop: () => void
}

export function createReader(language: string): Reader {
  const voice = localVoice(language)
  let rest = ''
  let stopped = false

  const say = (text: string) => {
    const words = speakable(text)
    if (!voice || stopped || !/[\p{L}\p{N}]/u.test(words)) return
    const utterance = new SpeechSynthesisUtterance(words)
    utterance.voice = voice
    utterance.lang = voice.lang
    speechSynthesis.speak(utterance)
  }

  return {
    hasVoice: voice !== undefined,
    add(text) {
      rest += text
      // Whole sentences, so the voice does not pause in the middle of one.
      const whole = /^[\s\S]*(?:[.!?…:;]["'»”)\]*_]*\s|\n)/.exec(rest)?.[0]
      if (!whole) return
      rest = rest.slice(whole.length)
      say(whole)
    },
    finish() {
      say(rest)
      rest = ''
    },
    stop() {
      stopped = true
      speechSynthesis.cancel()
    },
  }
}

export const canSpeak = () => 'speechSynthesis' in window

export const isSpeaking = () => speechSynthesis.speaking || speechSynthesis.pending
