import { useId, type ReactNode } from 'react'
import Markdown, { type Components } from 'react-markdown'

import { CopyButton } from '@/components/ui/CopyButton'
import { cn } from '@/lib/utils'

function CodeBlock({ children }: { children?: ReactNode }) {
  const codeId = useId()
  return (
    <div className="copyable mt-3">
      <CopyButton targetId={codeId} ariaLabel="Copy code" />
      <pre
        id={codeId}
        tabIndex={0}
        className="min-w-0 flex-1 overflow-x-auto rounded-lg border border-border bg-background p-3 pr-12 text-[13px] leading-6 focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:outline-none"
      >
        {children}
      </pre>
    </div>
  )
}

// Rendered as safe Markdown only: react-markdown never interprets raw HTML
// and strips unsafe link protocols, so content cannot inject markup or scripts.
const components: Components = {
  p: ({ children }) => <p className="leading-7 [&:not(:first-child)]:mt-3">{children}</p>,
  a: ({ children, href }) => (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="text-accent underline underline-offset-2 hover:text-accent-hover"
    >
      {children}
    </a>
  ),
  ul: ({ children }) => <ul className="mt-3 list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="mt-3 list-decimal space-y-1 pl-5">{children}</ol>,
  li: ({ children }) => <li className="leading-7">{children}</li>,
  h1: ({ children }) => <h3 className="mt-4 text-base font-semibold first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-4 text-base font-semibold first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-4 text-sm font-semibold first:mt-0">{children}</h4>,
  blockquote: ({ children }) => (
    <blockquote className="mt-3 border-l-2 border-border pl-3 text-muted">{children}</blockquote>
  ),
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  code: ({ children, className }) => (
    <code
      className={cn(
        'font-mono text-[13px]',
        // Inline code gets a chip; code inside <pre> keeps the block's own background.
        !className && 'rounded bg-elevated px-1 py-0.5 [pre_&]:bg-transparent [pre_&]:p-0',
      )}
    >
      {children}
    </code>
  ),
  // Only its text: loading an image tells its server whatever the address carries.
  img: ({ alt }) => <>{alt}</>,
  hr: () => <hr className="my-4 border-border" />,
}

export function MarkdownContent({ content }: { content: string }) {
  return <Markdown components={components}>{content}</Markdown>
}
