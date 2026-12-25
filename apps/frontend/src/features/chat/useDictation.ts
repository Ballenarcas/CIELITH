import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { ApiError } from '@/api/client'
import { transcribe } from '@/features/ai/api'
import { AI_USAGE_KEY } from '@/features/ai/useAi'

/** What the server takes: one channel, 16 bits, this many samples a second. */
const SAMPLE_RATE = 16_000

/** Browsers offer the microphone only over HTTPS or on localhost. */
export function canRecord(): boolean {
  return (
    // Without HTTPS `mediaDevices` is missing, whatever its type says.
    Boolean((navigator.mediaDevices as MediaDevices | undefined)?.getUserMedia) &&
    'MediaRecorder' in window &&
    'OfflineAudioContext' in window
  )
}

/** Each browser records in its own format; the plain samples are the same in all of them. */
async function toSamples(recording: Blob, maxSeconds: number): Promise<Int16Array<ArrayBuffer>> {
  const context = new OfflineAudioContext(1, 1, SAMPLE_RATE) // decoding resamples to its rate
  const audio = await context.decodeAudioData(await recording.arrayBuffer())
  const heard = audio.getChannelData(0).subarray(0, maxSeconds * SAMPLE_RATE)
  return Int16Array.from(heard, (sample) => Math.max(-1, Math.min(1, sample)) * 0x7fff)
}

function microphoneError(error: unknown): string {
  const name = error instanceof DOMException ? error.name : ''
  if (name === 'NotAllowedError')
    return 'CIELITH may not use the microphone. Allow it in the settings of the browser for this site.'
  if (name === 'NotFoundError') return 'No microphone was found.'
  return 'The microphone could not be started. Check that no other app is using it.'
}

/** Record, turn it into text and hand it over. Nothing is sent to the assistant. */
export function useDictation(maxSeconds: number, onText: (text: string) => void) {
  const client = useQueryClient()
  const [state, setState] = useState<'idle' | 'starting' | 'recording' | 'working'>('idle')
  const [seconds, setSeconds] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const gone = useRef(false)

  const stop = () => {
    if (recorder.current?.state === 'recording') recorder.current.stop()
  }

  // Leaving the conversation turns the microphone off and drops the recording.
  useEffect(() => {
    gone.current = false
    return () => {
      gone.current = true
      stop()
    }
  }, [])

  useEffect(() => {
    if (state !== 'recording') return
    const startedAt = Date.now()
    const timer = setInterval(() => {
      const elapsed = Math.floor((Date.now() - startedAt) / 1000)
      setSeconds(elapsed)
      if (elapsed >= maxSeconds) stop()
    }, 250)
    return () => clearInterval(timer)
  }, [state, maxSeconds])

  const finish = async (recording: Blob) => {
    setState('working')
    try {
      const samples = await toSamples(recording, maxSeconds).catch(() => null)
      if (gone.current) return
      if (!samples?.length) {
        setError('The recording is empty or damaged. Try again.')
        return
      }
      const text = await transcribe(samples).finally(() =>
        client.invalidateQueries({ queryKey: AI_USAGE_KEY }),
      )
      if (gone.current) return
      if (text) onText(text)
      else setError('Nothing was heard. Try again closer to the microphone.')
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? failure.message
          : 'The recording could not be turned into text. Try again.',
      )
    } finally {
      setState('idle')
    }
  }

  const start = async () => {
    setError(null)
    setSeconds(0)
    setState('starting')
    let stream: MediaStream | undefined
    const release = () => stream?.getTracks().forEach((track) => track.stop())
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } })
      if (gone.current) {
        release()
        return
      }
      const recording = new MediaRecorder(stream)
      const parts: Blob[] = []
      recording.ondataavailable = (event) => parts.push(event.data)
      // Also when the device takes the microphone away, as a phone call does.
      recording.onstop = () => {
        release()
        if (!gone.current) void finish(new Blob(parts))
      }
      recording.start()
      recorder.current = recording
      setState('recording')
    } catch (failure) {
      release()
      setError(microphoneError(failure))
      setState('idle')
    }
  }

  return { state, seconds, error, start, stop }
}
