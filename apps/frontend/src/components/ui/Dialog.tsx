import { useEffect, useId, useRef, type ReactNode } from 'react'

import { X } from '@/components/ui/icons'
import { cn } from '@/lib/utils'

let cachedDisplayTransition: boolean | undefined

function canTransitionDisplay(): boolean {
  if (cachedDisplayTransition !== undefined) return cachedDisplayTransition
  if (
    typeof window === 'undefined' ||
    !window.CSS?.supports?.('transition-behavior', 'allow-discrete') ||
    !document.body
  ) {
    return false
  }
  const probe = document.createElement('div')
  probe.style.cssText = 'transition: display 1s allow-discrete !important; display: block;'
  document.body.appendChild(probe)
  void getComputedStyle(probe).display
  probe.style.display = 'none'
  cachedDisplayTransition = getComputedStyle(probe).display === 'block'
  probe.remove()
  return cachedDisplayTransition
}

function supportsTopLayerExit(): boolean {
  return (
    typeof window !== 'undefined' &&
    Boolean(window.CSS?.supports?.('overlay', 'auto')) &&
    canTransitionDisplay()
  )
}

function isOutsideRect(event: PointerEvent, element: HTMLElement): boolean {
  const rect = element.getBoundingClientRect()
  return (
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  )
}

interface DialogProps {
  open: boolean
  onClose: () => void
  title: string
  description?: string
  children: ReactNode
  role?: 'dialog' | 'alertdialog'
  className?: string
}

export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  role = 'dialog',
  className,
}: DialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const onCloseRef = useRef(onClose)
  const titleId = useId()
  const descriptionId = useId()

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return

    let closing = false

    const closeAnimated = async () => {
      if (closing || !dialog.open) return
      closing = true
      if (!supportsTopLayerExit() && typeof dialog.getAnimations === 'function') {
        dialog.setAttribute('data-closing', '')
        const animations = dialog.getAnimations({ subtree: true })
        if (animations.length > 0) {
          await Promise.race([
            Promise.allSettled(animations.map((a) => a.finished)),
            new Promise<void>((resolve) => setTimeout(resolve, 400)),
          ])
        }
        if (!dialog.hasAttribute('data-closing')) {
          closing = false
          return
        }
        dialog.removeAttribute('data-closing')
      }
      if (typeof dialog.close === 'function') {
        dialog.close()
      } else {
        dialog.removeAttribute('open')
        onCloseRef.current()
      }
      closing = false
    }

    if (open) {
      dialog.removeAttribute('data-closing')
      if (!dialog.open) {
        if (typeof dialog.showModal === 'function') {
          dialog.showModal()
        } else {
          dialog.setAttribute('open', '')
        }
      }
      const initial = dialog.querySelector<HTMLElement>('[data-autofocus], [autofocus]')
      initial?.focus()
    } else if (dialog.open) {
      void closeAnimated()
    }

    const handleCancel = (event: Event) => {
      event.preventDefault()
      void closeAnimated()
    }

    const handleClose = () => {
      dialog.returnValue = ''
      onCloseRef.current()
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      // Fallback for environments (like jsdom) where Escape does not trigger native cancel.
      if (event.key === 'Escape' && dialog.open && typeof dialog.showModal !== 'function') {
        event.preventDefault()
        void closeAnimated()
      }
    }

    dialog.addEventListener('cancel', handleCancel)
    dialog.addEventListener('close', handleClose)
    dialog.addEventListener('keydown', handleKeyDown)

    // Light-dismiss fallback when `closedby="any"` is not supported (e.g. Safari).
    const needsClosedByFallback =
      typeof HTMLDialogElement !== 'undefined' && !('closedBy' in HTMLDialogElement.prototype)
    let pressedOutside = false
    const handlePointerDown = (event: PointerEvent) => {
      pressedOutside = isOutsideRect(event, dialog)
    }
    const handlePointerUp = (event: PointerEvent) => {
      if (pressedOutside && isOutsideRect(event, dialog)) {
        void closeAnimated()
      }
      pressedOutside = false
    }

    if (needsClosedByFallback) {
      dialog.addEventListener('pointerdown', handlePointerDown)
      dialog.addEventListener('pointerup', handlePointerUp)
    }

    return () => {
      dialog.removeEventListener('cancel', handleCancel)
      dialog.removeEventListener('close', handleClose)
      dialog.removeEventListener('keydown', handleKeyDown)
      if (needsClosedByFallback) {
        dialog.removeEventListener('pointerdown', handlePointerDown)
        dialog.removeEventListener('pointerup', handlePointerUp)
      }
    }
  }, [open])

  if (!open) return null

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: 'any' } as Record<string, string>)}
      role={role === 'alertdialog' ? 'alertdialog' : undefined}
      aria-labelledby={titleId}
      aria-describedby={description ? descriptionId : undefined}
      className={cn(
        'cielith-dialog overflow-y-auto rounded-t-xl border border-border bg-panel shadow-xl shadow-black/40 sm:rounded-xl',
        className,
      )}
    >
      <div className="flex items-start justify-between gap-4 p-5 pb-0 sm:p-6 sm:pb-0">
        <div className="space-y-1">
          <h2 id={titleId} className="text-base font-semibold tracking-tight text-foreground">
            {title}
          </h2>
          {description && (
            <p id={descriptionId} className="text-sm text-muted">
              {description}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="-mt-1 -mr-1 grid size-8 shrink-0 place-items-center rounded-md text-subtle transition-colors hover:bg-white/5 hover:text-foreground focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
        >
          <X className="size-4" aria-hidden />
        </button>
      </div>
      <div className="p-5 sm:p-6">{children}</div>
    </dialog>
  )
}
