import { cn } from '@/lib/utils'

export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        'grid size-7 shrink-0 place-items-center overflow-hidden rounded-md',
        className,
      )}
    >
      <img
        src="/logo.png"
        alt=""
        aria-hidden="true"
        className="size-full scale-[1.8] object-cover"
      />
    </span>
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
