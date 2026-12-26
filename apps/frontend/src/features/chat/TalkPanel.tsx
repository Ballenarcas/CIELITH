import { Button } from '@/components/ui/Button'
import { Soundwave } from '@/components/ui/icons'
import { cn } from '@/lib/utils'

import type { TalkPhase } from './talk'

const SAYS: Record<TalkPhase, string> = {
  starting: 'Starting the microphone…',
  listening: 'Listening. Speak when you want.',
  hearing: 'Listening… A pause sends it.',
  thinking: 'Thinking…',
  speaking: 'Speak or touch the screen to stop the voice.',
}

/** In place of the message box while you talk. */
export function TalkPanel({
  phase,
  noVoice,
  onEnd,
}: {
  phase: TalkPhase
  noVoice: boolean
  onEnd: () => void
}) {
  return (
    <div className="mx-auto w-full max-w-3xl pt-2">
      <div className="flex items-center gap-3 rounded-xl border border-accent bg-surface px-4 py-4">
        <Soundwave
          className={cn(
            'size-6 shrink-0',
            phase === 'hearing' || phase === 'speaking' ? 'text-accent' : 'text-subtle',
            phase !== 'listening' && 'motion-safe:animate-pulse',
          )}
          aria-hidden
        />
        <div className="min-w-0 flex-1">
          <p role="status" className="text-sm text-foreground">
            {SAYS[phase]}
          </p>
          <p className="text-xs text-subtle">
            {noVoice
              ? 'This device has no voice for that language, so answers are only written.'
              : 'What it changes waits here for your approval.'}
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={onEnd}>
          End
        </Button>
      </div>
    </div>
  )
}
