import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import { AI_USAGE_KEY } from '@/features/ai/useAi'

import { startTalk, type TalkOptions, type TalkPhase } from './talk'

type Asked = Pick<TalkOptions, 'ask' | 'cancel'>

/** Talk without hands. `phase` is null when it is off. */
export function useTalk(maxSeconds: number, { ask, cancel }: Asked) {
  const client = useQueryClient()
  const [phase, setPhase] = useState<TalkPhase | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [noVoice, setNoVoice] = useState(false)
  const talk = useRef<ReturnType<typeof startTalk> | null>(null)
  // The conversation may be created with the first sentence, while it is running.
  const latest = useRef<Asked>({ ask, cancel })
  useEffect(() => {
    latest.current = { ask, cancel }
  })

  const end = useCallback(() => talk.current?.end(), [])
  useEffect(() => end, [end])

  const start = useCallback(() => {
    if (talk.current) return
    setError(null)
    setNoVoice(false)
    talk.current = startTalk({
      maxSeconds,
      ask: (text, onText) => latest.current.ask(text, onText),
      cancel: () => latest.current.cancel(),
      onPhase: setPhase,
      onNoVoice: () => setNoVoice(true),
      onHeard: () => void client.invalidateQueries({ queryKey: AI_USAGE_KEY }),
      onEnd: (problem) => {
        talk.current = null
        setPhase(null)
        setError(problem)
      },
    })
  }, [client, maxSeconds])

  return { phase, error, noVoice, start, end }
}
