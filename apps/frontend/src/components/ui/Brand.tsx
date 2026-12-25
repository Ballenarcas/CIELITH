import { cn } from '@/lib/utils'

export function BrandMark({ className }: { className?: string }) {
  return (
    <img src="/logo.png" alt="" aria-hidden="true" className={cn('size-7 shrink-0', className)} />
  )
}

interface BrandProps {
  className?: string
  wordmarkClassName?: string
}

export function Brand({ className, wordmarkClassName }: BrandProps) {
  return (
    <span className={cn('inline-flex items-center gap-2.5', className)}>
      <BrandMark />
      <span
        className={cn(
          'text-[15px] leading-none font-medium tracking-[0.06em] text-foreground',
          wordmarkClassName,
        )}
      >
        CIELITH
      </span>
    </span>
  )
}
