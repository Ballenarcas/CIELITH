import { useInfiniteQuery, useQuery } from '@tanstack/react-query'

import { checkActivity, fetchActivity } from './api'

export function useActivity() {
  return useInfiniteQuery({
    queryKey: ['activity', 'list'],
    queryFn: ({ pageParam }) => fetchActivity(pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => {
      const next = last.offset + last.items.length
      return last.items.length > 0 && next < last.total ? next : undefined
    },
    // An entry added between two pages moves the rest down, so one can come twice.
    select: ({ pages }) => [
      ...new Map(pages.flatMap((page) => page.items).map((item) => [item.seq, item])).values(),
    ],
  })
}

export function useActivityCheck() {
  return useQuery({ queryKey: ['activity', 'check'], queryFn: checkActivity })
}
