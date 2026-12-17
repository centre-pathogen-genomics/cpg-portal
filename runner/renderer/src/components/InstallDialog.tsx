import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { InstallValuesFields } from "@/components/Data/databaseFields"
import RunTimeline, { type TimelinePhase } from "@/components/Runs/RunTimeline"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { humanReadableFileSize } from "@/lib/format"
import { api, errorMessage } from "../api"
import type {
  DatabasesPayload,
  DatabaseView,
  InstallMessage,
  ToolConfig,
} from "../contracts"
import { LogPanel } from "./LogPanel"

/** The installer's steps, in order. A step exists only once it is mentioned. */
const PHASES = [
  { id: "runtime", title: "Linux runtime" },
  { id: "environment", title: "Tool environment" },
  { id: "post-install", title: "Post-install" },
  { id: "databases", title: "Databases" },
] as const

const DONE_LINES = [
  "Linux runtime is already installed.",
  "Tool environment is already installed.",
  "Tool environment installed.",
  "Post-install finished.",
]

/** One database's install line says its phase is done. */
const DATABASE_DONE = /^Database .+ installed\.$/

const ANSI_ESCAPE = new RegExp(`${String.fromCharCode(27)}\\[[0-9;]*m`, "g")

/** The "still going" beats are not progress: a step's detail should show the
 * latest real output line instead of one of these. */
function isHeartbeat(line: string): boolean {
  return (
    /^Still installing the environment \(\d+s\)$/.test(line) ||
    /^Still running post-install \(\d+s\)$/.test(line)
  )
}

/** A step's detail is exactly one line: flatten any embedded newlines/tabs and
 * cap the length so a long package-manager line cannot wrap the timeline. */
const MAX_DETAIL_LENGTH = 120
function oneLine(line: string): string {
  const cleaned = line.replace(ANSI_ESCAPE, "").replace(/\s+/g, " ").trim()
  return cleaned.length > MAX_DETAIL_LENGTH
    ? `${cleaned.slice(0, MAX_DETAIL_LENGTH - 1)}…`
    : cleaned
}

function phaseOf(line: string): string | null {
  if (
    line.startsWith("Downloading Linux runtime") ||
    line.startsWith("Starting Linux runtime") ||
    line.startsWith("Setting up Linux runtime") ||
    line.startsWith("Linux runtime")
  )
    return "runtime"
  if (
    line.startsWith("Installing tool environment") ||
    line.startsWith("Tool environment") ||
    line.startsWith("Still installing the environment")
  )
    return "environment"
  if (
    line.startsWith("Running post-install") ||
    line.startsWith("Post-install") ||
    line.startsWith("Still running post-install")
  )
    return "post-install"
  if (line.startsWith("Installing database") || line.startsWith("Database "))
    return "databases"
  return null
}

/**
 * Turns the installer's log into the steps it went through: a step is active
 * while its lines keep coming (the heartbeat ones included) and done once its
 * closing line arrives. Steps the tool never mentions stay hidden.
 */
function buildTimeline(
  lines: string[],
  finished: boolean,
  failed: boolean,
  cancelled = false,
): TimelinePhase[] {
  const states: Record<string, TimelinePhase["state"]> = {}
  const details: Record<string, string> = {}
  for (const phase of PHASES) states[phase.id] = "pending"
  let current: string | null = null
  for (const line of lines) {
    const id = phaseOf(line)
    if (id) {
      if (DONE_LINES.includes(line) || DATABASE_DONE.test(line)) {
        states[id] = "completed"
        details[id] = ""
        current = null
      } else {
        states[id] = "active"
        current = id
        // A heartbeat only says the phase is alive; keep the last real line.
        if (!isHeartbeat(line)) details[id] = oneLine(line)
      }
      for (const phase of PHASES) {
        if (phase.id === id) break
        if (states[phase.id] === "active") states[phase.id] = "completed"
      }
      continue
    }
    // Output from the running package manager (and its errors) belongs to the
    // step that is running, so the step's detail tracks the latest line.
    if (current && !isHeartbeat(line)) {
      const cleaned = oneLine(line)
      if (cleaned) details[current] = cleaned
    }
  }
  if (finished || failed || cancelled) {
    // The installer's own error is a line that belongs to no step.
    const error = failed
      ? ([...lines].reverse().find((line) => phaseOf(line) === null) ?? "")
      : ""
    for (const phase of PHASES) {
      if (states[phase.id] === "active") {
        states[phase.id] = failed
          ? "failed"
          : cancelled
            ? "skipped"
            : "completed"
        if (failed && error) details[phase.id] = oneLine(error)
      }
    }
  }
  return PHASES.filter((phase) => states[phase.id] !== "pending").map(
    (phase) => ({
      id: phase.id,
      name: phase.title,
      state: states[phase.id],
      detail: details[phase.id] ?? "",
    }),
  )
}

export function InstallDialog({
  open,
  tool,
  installing,
  onRefreshStatus,
  onDismiss,
}: {
  open: boolean
  tool: ToolConfig | null
  installing: boolean
  onRefreshStatus: () => void
  onDismiss: () => void
}) {
  const [lines, setLines] = useState<string[]>([])
  const [working, setWorking] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [finished, setFinished] = useState(false)
  const [cancelled, setCancelled] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [databases, setDatabases] = useState<DatabaseView[]>([])
  // Keys the user chose to install. A required database preselects its default
  // version, which the user may change or clear.
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [values, setValues] = useState<Record<string, Record<string, string>>>(
    {},
  )
  const socketRef = useRef<WebSocket | null>(null)

  const closeSocket = useCallback(() => {
    socketRef.current?.close()
    socketRef.current = null
  }, [])

  const subscribe = useCallback(() => {
    closeSocket()
    const socket = new WebSocket(api.wsUrl("/install/logs"))
    socketRef.current = socket
    socket.onmessage = (event) => {
      let message: InstallMessage
      try {
        message = JSON.parse(String(event.data)) as InstallMessage
      } catch {
        return
      }
      if (message.type === "log") {
        setLines((previous) => [...previous, message.line].slice(-500))
      } else if (message.type === "state") {
        if (message.state === "installed") {
          closeSocket()
          setWorking(false)
          setFinished(true)
          setFailure(null)
          onRefreshStatus()
        } else if (message.state === "failed") {
          closeSocket()
          setWorking(false)
          setFinished(true)
          setFailure("Installation failed")
        } else if (message.state === "not_installed") {
          // The installer reports this after a cancel: it cleaned up what the
          // interrupted install made and is ready to be retried.
          closeSocket()
          setWorking(false)
          setCancelling(false)
          setFinished(true)
          setCancelled(true)
          setFailure(null)
          onRefreshStatus()
        }
      }
    }
    socket.onerror = () => {
      closeSocket()
      setWorking(false)
      setFailure(
        (previous) => previous ?? "The installation log connection was lost",
      )
    }
  }, [closeSocket, onRefreshStatus])

  useEffect(() => closeSocket, [closeSocket])

  useEffect(() => {
    if (!open) return
    let live = true
    void api
      .get<DatabasesPayload>("/data")
      .then((payload) => {
        if (!live) return
        setDatabases(payload.databases)
        // Preselect each required database's default version, unless this
        // machine already has a version of it: the requirement is met then,
        // and a rolling database would fetch its data again.
        const installedMounts = new Set(
          payload.databases
            .filter((view) => view.status === "installed")
            .map((view) => view.mount_name),
        )
        setSelected(
          new Set(
            payload.databases
              .filter(
                (view) =>
                  view.required &&
                  view.is_default &&
                  !installedMounts.has(view.mount_name),
              )
              .map((view) => view.key),
          ),
        )
      })
      .catch(() => {
        if (!live) return
        setDatabases([])
      })
    return () => {
      live = false
    }
  }, [open])

  useEffect(() => {
    if (!open || !installing || socketRef.current) return
    subscribe()
  }, [open, installing, subscribe])

  async function startInstall() {
    if (working) return
    setWorking(true)
    setFailure(null)
    setFinished(false)
    setCancelled(false)
    setCancelling(false)
    setLines([])
    try {
      await api.post(
        "/install",
        databases.length === 0
          ? undefined
          : {
              databases: databases
                .filter((view) => selected.has(view.key))
                .map((view) => ({
                  key: view.key,
                  vars: values[view.key] ?? {},
                })),
            },
      )
    } catch (error) {
      toast.error(errorMessage(error))
      setWorking(false)
      onRefreshStatus()
      return
    }
    subscribe()
  }

  async function cancelInstall() {
    if (cancelling) return
    setCancelling(true)
    try {
      await api.post("/install/cancel")
    } catch (error) {
      toast.error(errorMessage(error))
      setCancelling(false)
    }
  }

  const timeline = useMemo(
    () =>
      buildTimeline(
        lines,
        finished && !failure && !cancelled,
        Boolean(failure),
        cancelled,
      ),
    [lines, finished, failure, cancelled],
  )
  const busy = working || installing

  return (
    <Dialog open={open}>
      <DialogContent
        showCloseButton={false}
        onEscapeKeyDown={(event) => event.preventDefault()}
        onInteractOutside={(event) => event.preventDefault()}
        className="max-w-lg"
      >
        <DialogHeader>
          <DialogTitle>Install {tool?.name ?? "the tool"}</DialogTitle>
          <DialogDescription>
            The first start sets up the Linux runtime and installs the tool
            environment.
          </DialogDescription>
        </DialogHeader>

        <div className="max-h-[55vh] overflow-auto pr-1">
          {!busy && databases.length > 0 && (
            <div className="mb-4">
              <h3 className="mb-1 text-sm font-semibold">Databases</h3>
              <p className="text-muted-foreground mb-2 text-xs">
                A required database's default version is preselected; pick
                another version or uncheck it to install it later from the
                Databases panel.
              </p>
              <div className="grid gap-2">
                {databases.map((view) => {
                  const checked = selected.has(view.key)
                  const size = view.size_bytes
                  return (
                    <div key={view.key} className="rounded border p-2">
                      <div className="flex items-center gap-2">
                        <Checkbox
                          id={`install-db-${view.key}`}
                          checked={checked}
                          disabled={working || installing}
                          onCheckedChange={(next) => {
                            setSelected((previous) => {
                              const updated = new Set(previous)
                              if (next === true) updated.add(view.key)
                              else updated.delete(view.key)
                              return updated
                            })
                          }}
                        />
                        <label
                          htmlFor={`install-db-${view.key}`}
                          className="flex-1 text-sm"
                        >
                          {view.database.name} v{view.version}
                          {view.required && view.is_default
                            ? " (required)"
                            : ""}
                        </label>
                        {size ? (
                          <span className="text-muted-foreground text-xs">
                            {humanReadableFileSize(size)}
                          </span>
                        ) : null}
                      </div>
                      {checked && view.install_vars.length > 0 && (
                        <div className="mt-2 grid gap-3 pl-6">
                          <InstallValuesFields
                            vars={view.install_vars}
                            values={values[view.key] ?? {}}
                            onChange={(next) =>
                              setValues((previous) => ({
                                ...previous,
                                [view.key]: next,
                              }))
                            }
                            idPrefix={`install-db-${view.key}`}
                          />
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
          )}
          {timeline.length > 0 ? (
            <RunTimeline
              phases={timeline}
              title="Install timeline"
              steps={[]}
              logs=""
              status={finished ? "completed" : "running"}
              border
            />
          ) : (
            <p className="text-muted-foreground text-sm">
              Nothing has been installed yet.
            </p>
          )}

          {failure && (
            <p className="text-destructive mt-3 text-sm">{failure}</p>
          )}

          {cancelled && (
            <p className="text-muted-foreground mt-3 text-sm">
              Installation cancelled.
            </p>
          )}

          {lines.length > 0 && (
            <details className="mt-4">
              <summary className="text-muted-foreground cursor-pointer text-xs">
                Show the log
              </summary>
              <LogPanel lines={lines} className="mt-2 h-40" />
            </details>
          )}
        </div>

        <DialogFooter>
          {busy ? (
            <Button
              type="button"
              variant="destructive"
              disabled={cancelling}
              onClick={() => void cancelInstall()}
            >
              {cancelling ? "Cancelling…" : "Cancel"}
            </Button>
          ) : (
            <Button type="button" onClick={() => void startInstall()}>
              {failure || cancelled ? "Retry" : "Install"}
            </Button>
          )}
          <Button type="button" variant="ghost" onClick={onDismiss}>
            Close
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
