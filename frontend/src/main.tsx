import {
  MutationCache,
  QueryCache,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query"
import { createRouter, RouterProvider } from "@tanstack/react-router"
import { StrictMode } from "react"
import ReactDOM from "react-dom/client"
import { client } from "./client/client.gen"
import { ThemeProvider } from "./components/theme-provider"
import { Toaster } from "./components/ui/sonner"
import { getApiStatus } from "./lib/apiError"
import "./index.css"
import { UploadProvider } from "./context/UploadContext"
import { routeTree } from "./routeTree.gen"

client.setConfig({
  baseURL: import.meta.env.VITE_API_URL,
  auth: () => localStorage.getItem("access_token") ?? undefined,
})

const handleApiError = (error: unknown) => {
  const status = getApiStatus(error)
  if (status && [401, 403].includes(status)) {
    localStorage.removeItem("access_token")
    window.location.href = "/login"
  }
}
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (failureCount, error) => {
        // A 4xx answer is the server's verdict, not a hiccup: repeating it
        // only delays the error the page is about to show.
        const status = getApiStatus(error)
        if (status && status < 500) return false
        return failureCount < 3
      },
    },
  },
  queryCache: new QueryCache({
    onError: handleApiError,
  }),
  mutationCache: new MutationCache({
    onError: handleApiError,
  }),
})

const router = createRouter({ routeTree })
declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router
  }

  interface HistoryState {
    runOrigin?:
      | { kind: "tool" }
      | { kind: "file"; fileId: string; fileName: string; groupId?: string }
    fileOrigin?: { kind: "run"; runId: string; runName: string | null }
  }
}

// Root-scoped relay for the webR DRIVEFS /api/drive requests made by the
// JupyterLite R kernel (see frontend/public/drive-relay-sw.js). Registered from
// the portal so a whole-origin service worker exists to intercept the kernel's
// filesystem requests before they hit the backend. Registration is idempotent.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/drive-relay-sw.js").catch(console.warn)
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider defaultTheme="system" storageKey="vite-ui-theme">
      <QueryClientProvider client={queryClient}>
        <UploadProvider>
          <RouterProvider router={router} />
          <Toaster closeButton />
        </UploadProvider>
      </QueryClientProvider>
    </ThemeProvider>
  </StrictMode>,
)
