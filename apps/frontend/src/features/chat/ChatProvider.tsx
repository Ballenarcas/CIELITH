import type { ReactNode } from 'react'

import { ChatContext, useChatStream } from './useChat'

/** Above the pages, so a reply goes on being written while the owner looks at another one. */
export function ChatProvider({ children }: { children: ReactNode }) {
  return <ChatContext value={useChatStream()}>{children}</ChatContext>
}
