import { cn } from '@/lib/utils'

const sizes = {
  sm: 'size-8 text-[11px]',
  md: 'size-9 text-xs',
  lg: 'size-10 text-sm',
} as const

interface AvatarProps {
  name: string
  size?: keyof typeof sizes
  className?: string
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean).slice(0, 2)
  const value = parts.map((part) => part.charAt(0)).join('')
  return value.toUpperCase() || '?'
}

export function Avatar({ name, size = 'md', className }: AvatarProps) {
  return (
    <span
      aria-hidden
      className={cn(
        'inline-flex shrink-0 items-center justify-center rounded-lg border border-border bg-elevated font-mono font-medium text-muted',
        sizes[size],
        className,
      )}
    >
      {initials(name)}
    </span>
  )
}
