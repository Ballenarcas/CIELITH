import { useCallback, useSyncExternalStore } from 'react'

/**
 * What the owner is writing and has not sent or saved. It survives a change of page and a
 * session that ends, but it is never stored on the device: closing the app loses it.
 */
const drafts = new Map<string, string>()
const listeners = new Set<() => void>()

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function write(key: string, text: string | null): void {
  if (text === null) drafts.delete(key)
  else drafts.set(key, text)
  listeners.forEach((listener) => listener())
}

/** Puts back a text that could not be sent, unless another one is being written. */
export function restoreDraft(key: string, text: string): void {
  if (!drafts.get(key)) write(key, text)
}

/** For another person who uses this device. */
export function clearDrafts(): void {
  drafts.clear()
  listeners.forEach((listener) => listener())
}

type Change = string | null | ((current: string | null) => string | null)

/** The draft of `key`, or null if there is none. */
export function useDraft(key: string) {
  const draft = useSyncExternalStore(subscribe, () => drafts.get(key) ?? null)
  const setDraft = useCallback(
    (change: Change) =>
      write(key, typeof change === 'function' ? change(drafts.get(key) ?? null) : change),
    [key],
  )
  return [draft, setDraft] as const
}
