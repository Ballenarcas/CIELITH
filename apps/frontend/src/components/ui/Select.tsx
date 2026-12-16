import type { ComponentProps } from 'react'

import { cn } from '@/lib/utils'

import { fieldClass } from './Input'

export function Select({ className, ...props }: ComponentProps<'select'>) {
  return <select className={cn('brand-select h-10', fieldClass, className)} {...props} />
}
