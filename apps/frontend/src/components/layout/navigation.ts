import {
  Brain,
  History,
  LayoutDashboard,
  ListTodo,
  Mail,
  MessageSquare,
  Settings,
  type LucideIcon,
} from 'lucide-react'

export interface NavigationItem {
  label: string
  icon: LucideIcon
  to: string
}

export const navigation: NavigationItem[] = [
  { label: 'Overview', icon: LayoutDashboard, to: '/' },
  { label: 'Tasks', icon: ListTodo, to: '/tasks' },
  { label: 'Email', icon: Mail, to: '/mail' },
  { label: 'AI Assistant', icon: MessageSquare, to: '/assistant' },
  { label: 'Memory', icon: Brain, to: '/memory' },
  { label: 'Activity', icon: History, to: '/activity' },
  { label: 'Settings', icon: Settings, to: '/settings' },
]

export function pageTitleForPath(pathname: string): string {
  const path = pathname.replace(/\/+$/, '') || '/'
  // Nested routes (e.g. /assistant/:id) take the title of their section.
  const item = navigation.find(({ to }) => to === path || (to !== '/' && path.startsWith(`${to}/`)))
  return item?.label ?? 'Page not found'
}
