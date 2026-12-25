import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { ApiError } from '@/api/client'
import { transcribe } from '@/features/ai/api'
import { AI_USAGE_KEY } from '@/features/ai/useAi'

import { microphoneError, toSamples } from './microphone'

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
      const { text } = await transcribe(samples).finally(() =>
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
