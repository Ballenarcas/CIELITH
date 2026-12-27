import { useState } from 'react'

/**
 * A form field that shows the saved value until the owner changes it. If it is saved with
 * another value meanwhile, here or on another device, the field shows that one: an old form
 * must not bring back what was changed since.
 */
export function useEdited<T extends string | number | boolean | null>(saved: T) {
  const [edit, setEdit] = useState<{ from: T; value: T } | null>(null)
  const value = edit !== null && edit.from === saved ? edit.value : saved
  return [value, (next: T) => setEdit({ from: saved, value: next })] as const
}
