import { lazy } from 'react'
import type { RouteObject } from 'react-router-dom'

import { AppLayout } from '@/components/layout/AppLayout'
import { RequireAuth } from '@/features/auth/RequireAuth'
import { LoginPage } from '@/pages/LoginPage'
import { NotFoundPage } from '@/pages/NotFoundPage'
import { OverviewPage } from '@/pages/OverviewPage'
import { RouteErrorPage } from '@/pages/RouteErrorPage'

// Feature pages load on demand; the shell, sign-in and overview stay in the main bundle.
const TasksPage = lazy(() => import('@/pages/TasksPage').then((m) => ({ default: m.TasksPage })))
const MailPage = lazy(() => import('@/pages/MailPage').then((m) => ({ default: m.MailPage })))
const MemoryPage = lazy(() => import('@/pages/MemoryPage').then((m) => ({ default: m.MemoryPage })))
const ActivityPage = lazy(() =>
  import('@/pages/ActivityPage').then((m) => ({ default: m.ActivityPage })),
)
const AssistantPage = lazy(() =>
  import('@/pages/AssistantPage').then((m) => ({ default: m.AssistantPage })),
)
const SettingsPage = lazy(() =>
  import('@/pages/SettingsPage').then((m) => ({ default: m.SettingsPage })),
)

export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage />, errorElement: <RouteErrorPage /> },
  {
    element: <RequireAuth />,
    errorElement: <RouteErrorPage />,
    children: [
      {
        element: <AppLayout />,
        children: [
          {
            // A page that crashes is replaced inside the shell, so navigation keeps working.
            errorElement: <RouteErrorPage />,
            children: [
              { index: true, element: <OverviewPage /> },
              { path: 'tasks', element: <TasksPage /> },
              { path: 'mail/:emailId?', element: <MailPage /> },
              // One route for the list, a new chat and an open chat, so a reply that is
              // streaming survives the move from /assistant/new to /assistant/<id>.
              { path: 'assistant/:conversationId?', element: <AssistantPage /> },
              { path: 'memory', element: <MemoryPage /> },
              { path: 'activity', element: <ActivityPage /> },
              { path: 'settings', element: <SettingsPage /> },
              { path: '*', element: <NotFoundPage /> },
            ],
          },
        ],
      },
    ],
  },
]
