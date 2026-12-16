import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

interface SectionHeaderProps {
  title: string
  description?: string
  action?: ReactNode
  className?: string
  id?: string
}

export function SectionHeader({ title, description, action, className, id }: SectionHeaderProps) {
  return (
    <div
      className={cn('flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between', className)}
    >
      <div className="space-y-1">
        <h2 id={id} className="text-base font-medium text-foreground">
          {title}
        </h2>
        {description && <p className="text-sm text-muted">{description}</p>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  )
}
