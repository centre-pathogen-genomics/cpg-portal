import { AxiosError } from "axios"

/** The HTTP status behind a failed API call, or null for non-HTTP failures. */
export const getApiStatus = (error: unknown): number | null =>
  error instanceof AxiosError
    ? (error.response?.status ?? error.status ?? null)
    : null
