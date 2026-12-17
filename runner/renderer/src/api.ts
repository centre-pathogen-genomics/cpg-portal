let sessionToken = ""
// Development serves the UI from vite while the API comes from the app's own
// server, so the window is told that origin. Same origin otherwise.
let apiOrigin = ""
// The tool whose API this page talks to: `/t/<id>` on that origin.
let apiBase = ""

export function setApiOrigin(value: string | null): void {
  apiOrigin = (value ?? "").replace(/\/+$/, "")
}

export function setApiBase(value: string | null): void {
  apiBase = (value ?? "").replace(/\/+$/, "")
}

/** Where a tool's API lives: its prefix on the app's one origin. */
export function toolApiBase(toolId: string): string {
  return `${apiOrigin}/t/${encodeURIComponent(toolId)}`
}

export function setSessionToken(value: string | null): void {
  sessionToken = value ?? ""
}

export function getToken(): string {
  return window.cpgRunner?.token || sessionToken
}

export class ApiError extends Error {
  readonly status: number
  readonly detail: string
  readonly payload: unknown

  constructor(status: number, detail: string, payload: unknown) {
    super(detail)
    this.name = "ApiError"
    this.status = status
    this.detail = detail
    this.payload = payload
  }
}

// Electron wraps an error thrown by the main process as "Error invoking remote
// method '<channel>': Error: <message>"; only the message is for the user.
const IPC_ERROR_PREFIX =
  /^Error invoking remote method '[^']*': (?:\w*Error: )?/

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail
  if (error instanceof Error) return error.message.replace(IPC_ERROR_PREFIX, "")
  return String(error)
}

async function toApiError(response: Response): Promise<ApiError> {
  // A refused tool answers in plain text with the runner's own message, which
  // is the only explanation the page can show.
  const body = await response.text().catch(() => "")
  let payload: unknown = null
  if (body !== "") {
    try {
      payload = JSON.parse(body)
    } catch {
      payload = null
    }
  }
  const detailValue = (payload as { detail?: unknown } | null)?.detail
  const detail =
    typeof detailValue === "string"
      ? detailValue
      : detailValue
        ? JSON.stringify(detailValue)
        : body.trim() !== ""
          ? body.trim()
          : `${response.status} ${response.statusText}`
  return new ApiError(response.status, detail, payload)
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
): Promise<T> {
  const response = await fetch(`${apiBase}/api${path}`, {
    method,
    headers: {
      "X-CPG-Token": getToken(),
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw await toApiError(response)
  if (response.status === 204) return undefined as T
  const text = await response.text()
  return (text ? JSON.parse(text) : undefined) as T
}

function eventUrl(path: string): URL {
  const url = new URL(`${apiBase}/api${path}`, window.location.origin)
  url.searchParams.set("token", getToken())
  return url
}

function socketUrl(path: string): string {
  const url = eventUrl(path)
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:"
  return url.toString()
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  delete: <T>(path: string) => request<T>("DELETE", path),
  async blob(path: string): Promise<Blob> {
    const response = await fetch(`${apiBase}/api${path}`, {
      headers: { "X-CPG-Token": getToken() },
    })
    if (!response.ok) throw await toApiError(response)
    return response.blob()
  },
  wsUrl: socketUrl,
  doctorEventsUrl: () => eventUrl("/doctor/events").toString(),
}
