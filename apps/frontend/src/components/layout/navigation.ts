import {
  Brain,
  History,
  LayoutDashboard,
  ListTodo,
  Mail,
  MessageSquare,
  Plug,
  Settings,
  Workflow,
  type LucideIcon,
} from 'lucide-react'

export interface NavigationItem {
  label: string
  icon: LucideIcon
  to?: string
  soon?: boolean
}

export interface NavigationSection {
  title: string
  items: NavigationItem[]
}

export const navigationSections: NavigationSection[] = [
  {
    title: 'Workspace',
    items: [
      { label: 'Overview', icon: LayoutDashboard, to: '/' },
      { label: 'Tasks', icon: ListTodo, to: '/tasks' },
      { label: 'Email', icon: Mail, to: '/mail' },
    ],
  },
  {
    title: 'Intelligence',
    items: [
      { label: 'AI Assistant', icon: MessageSquare, to: '/assistant' },
      { label: 'Memory', icon: Brain, to: '/memory' },
      { label: 'Activity', icon: History, to: '/activity' },
    ],
  },
  {
    title: 'System',
    items: [
      { label: 'Integrations', icon: Plug, soon: true },
      { label: 'Automations', icon: Workflow, soon: true },
      { label: 'Settings', icon: Settings, to: '/settings' },
    ],
  },
]

export function pageTitleForPath(pathname: string): string {
  const path = pathname.replace(/\/+$/, '') || '/'
  // Nested routes (e.g. /assistant/:id) take the title of their section.
  const item = navigationSections
    .flatMap((section) => section.items)
    .find(({ to }) => to && (to === path || (to !== '/' && path.startsWith(`${to}/`))))
  return item?.label ?? 'Page not found'
}
