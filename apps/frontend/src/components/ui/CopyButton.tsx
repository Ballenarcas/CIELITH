import { useEffect } from 'react'

import { Check, Copy } from '@/components/ui/icons'
import { cn } from '@/lib/utils'

interface CommandEventLike extends Event {
  readonly command: string
  readonly source: Element | null
}

const timers = new WeakMap<HTMLElement, ReturnType<typeof setTimeout>>()
let lastMessage = ''
let listenerInstalled = false

function legacyCopy(text: string): boolean {
  const previousFocus =
    document.activeElement instanceof HTMLElement ? document.activeElement : null
  const field = Object.assign(document.createElement('textarea'), { value: text })
  field.setAttribute('readonly', '')
  field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0'
  document.body.append(field)
  field.select()
  try {
    return document.execCommand('copy')
  } finally {
    field.remove()
    previousFocus?.focus({ preventScroll: true })
  }
}

function report(button: HTMLElement, ok: boolean): void {
  const tip = button.nextElementSibling
  const prev = timers.get(button)
  if (prev !== undefined) clearTimeout(prev)

  button.removeAttribute('data-copied')
  button.removeAttribute('data-failed')

  // VoiceOver skips repeated identical announcements in the same live region;
  // appending a non-breaking space differentiates consecutive clicks cleanly.
  let message = ok ? 'Copied' : 'Copy failed'
  if (message === lastMessage) message += '\u00A0'
  lastMessage = message

  if (tip) tip.textContent = ''
  void button.offsetWidth
  button.setAttribute(ok ? 'data-copied' : 'data-failed', '')
  requestAnimationFrame(() => {
    if (tip) tip.textContent = message
  })

  timers.set(
    button,
    setTimeout(() => {
      button.removeAttribute('data-copied')
      button.removeAttribute('data-failed')
      if (tip) tip.textContent = ''
    }, 2000),
  )
}

async function copyFromTarget(button: HTMLElement, target: HTMLElement): Promise<void> {
  const raw =
    target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement
      ? target.value
      : (target.innerText ?? target.textContent ?? '')
  const text = raw.trim()
  if (!text) return

  try {
    await navigator.clipboard.writeText(text)
    report(button, true)
  } catch {
    try {
      if (legacyCopy(text)) {
        report(button, true)
        return
      }
    } catch {
      // Fall through to report failure cleanly.
    }
    report(button, false)
  }
}

function ensureCopyCommandListener(): void {
  if (listenerInstalled || typeof window === 'undefined') return
  listenerInstalled = true

  if ('CommandEvent' in window) {
    // `command` events do not bubble: listen in the capture phase on document.
    document.addEventListener(
      'command',
      (event) => {
        const cmd = event as CommandEventLike
        if (
          cmd.command === '--copy' &&
          cmd.source instanceof HTMLElement &&
          cmd.target instanceof HTMLElement
        ) {
          void copyFromTarget(cmd.source, cmd.target)
        }
      },
      true,
    )
    return
  }

  // Fallback for browsers without Invoker Commands: register only this path so a click never copies twice.
  document.addEventListener('click', (event) => {
    if (event.defaultPrevented) return
    const origin = event.target instanceof Element ? event.target : null
    const button = origin?.closest<HTMLButtonElement>('button[command="--copy"]')
    if (!button) return
    const targetId = button.getAttribute('commandfor')
    if (!targetId) return
    const target = document.getElementById(targetId)
    if (target) void copyFromTarget(button, target)
  })
}

interface CopyButtonProps {
  /** ID of the element whose text will be copied. */
  targetId: string
  /** Visible text label; when omitted, `ariaLabel` names the icon-only button. */
  label?: string
  /** Accessible name for icon-only buttons. */
  ariaLabel?: string
  className?: string
}

export function CopyButton({ targetId, label, ariaLabel, className }: CopyButtonProps) {
  useEffect(() => {
    ensureCopyCommandListener()
  }, [])

  const commandAttrs = {
    command: '--copy',
    commandfor: targetId,
  } as Record<string, string>

  return (
    <span className="copy-control">
      <button
        type="button"
        {...commandAttrs}
        aria-label={label ? undefined : (ariaLabel ?? 'Copy')}
        title={label ?? ariaLabel ?? 'Copy'}
        className={cn(
          'copy-button inline-flex items-center justify-center gap-1.5 rounded-md text-xs text-subtle transition-colors hover:bg-white/5 hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none',
          label ? 'px-2 py-1' : 'border border-border/80 bg-panel/95 p-1.5',
          className,
        )}
      >
        <Copy className="copy-icon-idle size-3.5 shrink-0" aria-hidden />
        <Check className="copy-icon-done size-3.5 shrink-0 text-success" aria-hidden />
        {label && <span>{label}</span>}
      </button>
      <span className="copy-tip" role="status" />
    </span>
  )
}
