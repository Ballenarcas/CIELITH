import { useHealth } from './useHealth'

/** Says nothing while everything works; only a problem is worth the owner's attention. */
export function StatusIndicator() {
  const { data, isPending, isError } = useHealth()
  const offline = !isPending && (isError || data?.status !== 'ok')

  return (
    <div role="status">
      {offline && (
        <span className="inline-flex items-center gap-2 text-sm text-danger">
          <span aria-hidden className="size-1.5 rounded-full bg-danger" />
          Backend unavailable
        </span>
      )}
    </div>
  )
}
