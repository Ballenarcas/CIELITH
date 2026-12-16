import type { ComponentProps } from 'react'

import { cn } from '@/lib/utils'

/** Shared look of text-like form controls (Input, Textarea, Select). */
export const fieldClass =
  'w-full rounded-lg border border-border bg-background px-3 text-sm text-foreground transition-colors outline-none placeholder:text-subtle hover:border-border/80 focus:border-accent focus:ring-1 focus:ring-accent aria-[invalid=true]:border-danger aria-[invalid=true]:focus:ring-danger'

export function Input({ className, ...props }: ComponentProps<'input'>) {
  return <input className={cn('h-10', fieldClass, className)} {...props} />
}
