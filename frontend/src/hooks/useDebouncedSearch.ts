import {
  type DefaultError,
  type QueryKey,
  type UseQueryOptions,
  useQuery,
} from "@tanstack/react-query"
import { useEffect, useState } from "react"

export function useDebouncedSearch<TData, TKey extends QueryKey>(
  input: string,
  options: (query: string) => UseQueryOptions<TData, DefaultError, TData, TKey>,
  enabled = true,
) {
  const query = input.trim()
  const active = enabled && query !== ""
  const [settledQuery, setSettledQuery] = useState("")
  const ready = active && query === settledQuery

  useEffect(() => {
    if (!active || ready) return
    const timer = setTimeout(() => setSettledQuery(query), 250)
    return () => clearTimeout(timer)
  }, [active, query, ready])

  const result = useQuery({ ...options(settledQuery), enabled: ready })

  // The previous query can finish during debounce; only expose the current one.
  return {
    query,
    data: ready ? result.data : undefined,
    isSearching: active && (!ready || result.isPending),
    isError: ready && result.isError,
  }
}
