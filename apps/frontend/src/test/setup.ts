import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

import { clearDrafts } from '@/lib/drafts'

// Lazy-loaded pages are imported on first render, which can exceed the 1 s default.
configure({ asyncUtilTimeout: 5000 })

afterEach(() => {
  cleanup()
  clearDrafts()
  vi.unstubAllGlobals()
})
