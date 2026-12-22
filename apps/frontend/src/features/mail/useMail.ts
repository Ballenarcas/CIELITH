import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'

import { fetchEmail, fetchEmails, fetchMailStatus, type EmailListParams } from './api'

export function useMailStatus() {
  return useQuery({ queryKey: ['mail', 'status'], queryFn: fetchMailStatus })
}

export function useEmails(params: EmailListParams) {
  return useInfiniteQuery({
    queryKey: ['mail', 'list', params],
    queryFn: ({ pageParam }) => fetchEmails(params, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => {
      const next = last.offset + last.items.length
      return last.items.length > 0 && next < last.total ? next : undefined
    },
    // One that arrives between two pages moves the rest down, so one can come twice.
    select: ({ pages }) => [
      ...new Map(pages.flatMap((page) => page.items).map((item) => [item.id, item])).values(),
    ],
    placeholderData: keepPreviousData,
  })
}

export function useEmail(id: string) {
  return useQuery({ queryKey: ['mail', 'email', id], queryFn: () => fetchEmail(id) })
}
