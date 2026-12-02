import { LoaderCircle } from "lucide-react"
import { useCallback, useEffect, useMemo, useState } from "react"
import { toast } from "sonner"
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog"
import {
  InstallValuesFields,
  STATUS_LABEL,
  STATUS_VARIANT,
  sizeLabel,
} from "@/components/Data/databaseFields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { humanReadableDateTime } from "@/utils"
import { api, errorMessage } from "../api"
import type {
  DatabasesPayload,
  DatabaseView,
  StatusPayload,
} from "../contracts"

type InstallTarget = { view: DatabaseView; mode: "install" | "update" }

/** One database with its versions; the pack attaches it under a mount. */
type DatabaseGroup = {
  mount: string
  name: string
  description: string | null
  versions: DatabaseView[]
}

function label(view: DatabaseView): string {
  return `${view.database.name} v${view.version}`
}

/**
 * The tool's databases: what its pack attached, which versions are installed,
 * and the actions to install, update, uninstall or promote one.
 *
 * The bytes are shared by every tool on this machine, so an install or an
 * update changes what the other tools mount too.
 */
export function DatabasesPanel({
  status,
  onChanged,
}: {
  status: StatusPayload
  onChanged: () => void
}) {
  const [payload, setPayload] = useState<DatabasesPayload | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [installTarget, setInstallTarget] = useState<InstallTarget | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  // Add a pinned version: its label, the command for that snapshot, and the
  // size the portal should expect.
  const [newVersion, setNewVersion] = useState("")
  const [newCommand, setNewCommand] = useState("")
  const [newSize, setNewSize] = useState("")
  const [uninstallTarget, setUninstallTarget] = useState<DatabaseView | null>(
    null,
  )

  const load = useCallback(async () => {
    try {
      setPayload(await api.get<DatabasesPayload>("/data"))
      setError(null)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!status.installing) return
    const timer = setInterval(() => void load(), 2000)
    return () => clearInterval(timer)
  }, [status.installing, load])

  const groups = useMemo(() => {
    const grouped = new Map<string, DatabaseGroup>()
    for (const view of payload?.databases ?? []) {
      const key = `${view.mount_name}\u0000${view.database.name}`
      const group = grouped.get(key) ?? {
        mount: view.mount_name,
        name: view.database.name,
        description: view.database.description,
        versions: [],
      }
      group.versions.push(view)
      grouped.set(key, group)
    }
    return [...grouped.values()]
  }, [payload])

  async function runInstall(
    view: DatabaseView,
    mode: InstallTarget["mode"],
    supplied: Record<string, string>,
  ) {
    if (busy) return
    setBusy(view.key)
    try {
      const path = `/data/${encodeURIComponent(view.key)}/${mode}`
      const pinned = view.database.versioning === "pinned"
      const size = Number.parseInt(newSize, 10)
      const result = await api.post<DatabaseView>(
        path,
        mode === "update"
          ? {
              vars: supplied,
              create_new: true,
              version: pinned ? newVersion.trim() || null : null,
              install_command: pinned ? newCommand.trim() || null : null,
              size_bytes: pinned && Number.isFinite(size) ? size : null,
            }
          : { vars: supplied },
      )
      toast.success(
        mode === "update"
          ? `Installed ${label(result)}`
          : `Installed ${label(view)}`,
      )
      setInstallTarget(null)
      setValues({})
      setNewVersion("")
      await load()
      onChanged()
    } catch (failure) {
      toast.error(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  async function makeDefault(view: DatabaseView) {
    if (busy) return
    setBusy(view.key)
    try {
      await api.post(`/data/${encodeURIComponent(view.key)}/default`)
      toast.success(`${label(view)} is now the default`)
      await load()
      onChanged()
    } catch (failure) {
      toast.error(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  async function uninstall(view: DatabaseView) {
    if (busy) return
    setBusy(view.key)
    try {
      setPayload(
        await api.delete<DatabasesPayload>(
          `/data/${encodeURIComponent(view.key)}`,
        ),
      )
      toast.success(`Uninstalled ${label(view)}`)
      setUninstallTarget(null)
      onChanged()
    } catch (failure) {
      toast.error(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  return (
    <div id="databases-panel" className="grid gap-3">
      <p className="text-muted-foreground text-sm">
        Database versions come from the tool&apos;s pack. Attach or add versions
        on the portal, then update the tool here.
      </p>
      {error && <p className="text-destructive text-sm">{error}</p>}
      {!error && payload === null && (
        <p className="text-muted-foreground text-sm">Loading databases…</p>
      )}
      {!error && payload !== null && groups.length === 0 && (
        <p className="text-muted-foreground text-sm">
          This tool has no databases.
        </p>
      )}
      {groups.length > 0 && (
        <div className="grid gap-4">
          {groups.map((group) => {
            const installed = group.versions.filter(
              (view) => view.status === "installed",
            )
            const available = group.versions.filter(
              (view) => view.status !== "installed",
            )
            const required = group.versions.some((view) => view.required)
            // The install command fetches current data, so every version
            // here is the date this machine installed it.
            const rolling = group.versions.every(
              (view) => view.database.versioning === "rolling",
            )
            // The sidecar runs one install at a time.
            const blocked = busy !== null || status.installing
            // One pending version needs no chip: the section says what it is.
            const showVersion = group.versions.length > 1
            // Adding a version is a database action, not a per-version one:
            // it builds from the mounted default, else the first installed
            // version, else the first pack version (a pinned database always
            // has one). A rolling database with nothing installed updates
            // from its pack prompt, which is the "fetch current data" action.
            const rollingPrompt = rolling ? available[0] : undefined
            const updateView =
              installed.find((view) => view.is_default) ??
              installed[0] ??
              rollingPrompt ??
              available[0]
            // Both header actions build a new version: Add version for a
            // pinned database, Update to latest for a rolling one.
            const updateMode = "update"
            return (
              <div
                key={`${group.mount}-${group.name}`}
                className="rounded border"
              >
                <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
                  <h3 className="text-sm font-semibold">{group.name}</h3>
                  <span className="text-muted-foreground text-xs">
                    /data/{group.mount}
                  </span>
                  {group.description && (
                    <span className="text-muted-foreground hidden truncate text-xs sm:inline">
                      {group.description}
                    </span>
                  )}
                  <span className="text-muted-foreground text-xs">
                    {group.versions.length} version
                    {group.versions.length === 1 ? "" : "s"}
                  </span>
                  {required && <Badge variant="secondary">required</Badge>}
                  {rolling && (
                    <Badge
                      variant="outline"
                      title="Each install fetches current data and is dated at install time"
                    >
                      Rolling
                    </Badge>
                  )}
                  {installed.length === 0 && required && (
                    <span className="text-destructive text-xs">
                      a required database is not installed
                    </span>
                  )}
                  {updateView && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="ml-auto"
                      disabled={blocked}
                      onClick={() => {
                        setInstallTarget({ view: updateView, mode: updateMode })
                        setValues({})
                        setNewVersion("")
                        setNewCommand(updateView.install_command)
                        setNewSize(
                          updateView.size_bytes
                            ? String(updateView.size_bytes)
                            : "",
                        )
                      }}
                    >
                      {rolling ? "Update to latest" : "Add version"}
                    </Button>
                  )}
                </div>

                <div className="px-3 py-2">
                  <p className="text-muted-foreground mb-1 text-[11px] font-medium tracking-wide uppercase">
                    Installed
                  </p>
                  {installed.length === 0 ? (
                    <p className="text-muted-foreground text-sm">
                      Nothing installed on this computer yet.
                    </p>
                  ) : (
                    <div className="grid gap-1">
                      {installed.map((view) => {
                        const size = sizeLabel(view)
                        const installing =
                          busy === view.key || view.status === "installing"
                        return (
                          <div key={view.key} className="text-sm">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <input
                                  type="radio"
                                  className="accent-primary size-3.5"
                                  name={`default-${group.mount}-${group.name}`}
                                  checked={view.is_default}
                                  disabled={blocked}
                                  title="The version runs mount"
                                  aria-label={`Use v${view.version} for runs`}
                                  onChange={() => void makeDefault(view)}
                                />
                                <span className="font-medium">
                                  v{view.version}
                                </span>
                                {size && (
                                  <span className="text-muted-foreground text-xs">
                                    {size}
                                  </span>
                                )}
                                {view.installed_at && (
                                  <span className="text-muted-foreground text-xs">
                                    installed{" "}
                                    {humanReadableDateTime(view.installed_at)}
                                  </span>
                                )}
                              </div>
                            </div>
                            {installing ? (
                              <span className="text-muted-foreground flex items-center gap-1 text-xs">
                                <LoaderCircle className="size-3.5 animate-spin" />
                                Installing
                              </span>
                            ) : (
                              <Button
                                type="button"
                                size="sm"
                                variant="destructive"
                                disabled={blocked}
                                onClick={() => setUninstallTarget(view)}
                              >
                                {view.local &&
                                view.database.versioning === "rolling"
                                  ? "Uninstall and delete"
                                  : "Uninstall"}
                              </Button>
                            )}
                            </div>
                            <details className="mt-1">
                              <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
                                {view.installation_log || view.error
                                  ? "Command and install log"
                                  : "Command"}
                              </summary>
                              <pre className="mt-1 rounded-md bg-muted p-2 font-mono text-xs whitespace-pre-wrap break-words">
                                {view.install_command}
                              </pre>
                              {view.error && (
                                <pre className="text-destructive mt-1 max-h-48 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap break-words">
                                  {view.error}
                                </pre>
                              )}
                              {view.installation_log && (
                                <pre className="mt-1 max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap break-words">
                                  {view.installation_log}
                                </pre>
                              )}
                            </details>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>

                {!rolling && available.length > 0 && (
                  <div className="border-t px-3 py-2">
                    <p className="text-muted-foreground mb-1 text-[11px] font-medium tracking-wide uppercase">
                      Available in the pack
                    </p>
                    <div className="grid gap-1">
                      {available.map((view) => {
                        const size = sizeLabel(view)
                        // A tool install runs each required database's
                        // default version after the environment, so a required
                        // default still missing is part of the install.
                        const installing =
                          busy === view.key ||
                          view.status === "installing" ||
                          (status.installing &&
                            view.required &&
                            view.is_default &&
                            view.status === "uninstalled")
                        return (
                          <div key={view.key} className="text-sm">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                {showVersion && (
                                  <span className="text-muted-foreground">
                                    v{view.version}
                                  </span>
                                )}
                                <Badge variant={STATUS_VARIANT[view.status]}>
                                  {STATUS_LABEL[view.status]}
                                </Badge>
                                {size && (
                                  <span className="text-muted-foreground text-xs">
                                    {size}
                                  </span>
                                )}
                              </div>
                            </div>
                            {installing ? (
                              <span className="text-muted-foreground flex items-center gap-1 text-xs">
                                <LoaderCircle className="size-3.5 animate-spin" />
                                Installing
                              </span>
                            ) : (
                              <Button
                                type="button"
                                size="sm"
                                disabled={blocked}
                                onClick={() => {
                                  setInstallTarget({ view, mode: "install" })
                                  setValues({})
                                }}
                              >
                                {view.status === "failed" ? "Retry" : "Install"}
                              </Button>
                            )}
                            </div>
                            <details className="mt-1">
                              <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
                                {view.installation_log || view.error
                                  ? "Command and install log"
                                  : "Command"}
                              </summary>
                              <pre className="mt-1 rounded-md bg-muted p-2 font-mono text-xs whitespace-pre-wrap break-words">
                                {view.install_command}
                              </pre>
                              {view.error && (
                                <pre className="text-destructive mt-1 max-h-48 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap break-words">
                                  {view.error}
                                </pre>
                              )}
                              {view.installation_log && (
                                <pre className="mt-1 max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap break-words">
                                  {view.installation_log}
                                </pre>
                              )}
                            </details>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      <Dialog
        open={installTarget !== null}
        onOpenChange={(open) => {
          if (!open) {
            setInstallTarget(null)
            setValues({})
            setNewVersion("")
            setNewCommand("")
            setNewSize("")
          }
        }}
      >
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {installTarget?.mode === "install"
                ? `Install ${
                    installTarget ? label(installTarget.view) : "database"
                  }`
                : installTarget?.view.database.versioning === "rolling"
                  ? `Update ${installTarget?.view.database.name ?? ""} to latest`
                  : `Add a version of ${installTarget?.view.database.name ?? ""}`}
            </DialogTitle>
            <DialogDescription>
              {installTarget?.view.database.versioning === "rolling"
                ? installTarget.mode === "update"
                  ? "Fetches today's data and installs it as a new version dated at install time; the earlier version keeps its bytes."
                  : "Fetches today's data on this computer and dates it at install time; every tool that uses this database shares the result."
                : installTarget?.mode === "update"
                  ? "Give the upstream version and the command for that snapshot, usually a new tarball URL. Runs switch to it as soon as it finishes installing."
                  : "Runs this database's install command on this computer. The installed bytes are shared by every tool that uses this version."}
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            {installTarget?.mode === "update" &&
              installTarget.view.database.versioning === "pinned" && (
                <>
                  <div>
                    <Label htmlFor="new-database-version">Version *</Label>
                    <Input
                      id="new-database-version"
                      className="mt-2"
                      value={newVersion}
                      onChange={(event) => setNewVersion(event.target.value)}
                      placeholder="e.g. 20260626"
                    />
                  </div>
                  <div>
                    <Label htmlFor="new-database-command">
                      Install command
                    </Label>
                    <textarea
                      id="new-database-command"
                      className="border-input focus-visible:border-ring focus-visible:ring-ring/50 mt-2 min-h-24 w-full rounded-md border bg-transparent px-3 py-2 font-mono text-sm outline-none focus-visible:ring-[3px]"
                      value={newCommand}
                      onChange={(event) => setNewCommand(event.target.value)}
                    />
                    <p className="text-muted-foreground mt-1 text-xs">
                      Prefilled from the database template. Change it here for a
                      version that fetches something else.
                    </p>
                  </div>
                  <div>
                    <Label htmlFor="new-database-size">
                      Expected size in bytes
                    </Label>
                    <Input
                      id="new-database-size"
                      type="number"
                      min={0}
                      className="mt-2"
                      value={newSize}
                      onChange={(event) => setNewSize(event.target.value)}
                      placeholder="Optional"
                    />
                  </div>
                </>
              )}
            <InstallValuesFields
              vars={installTarget?.view.install_vars ?? []}
              values={values}
              onChange={setValues}
              idPrefix={`db-install-${installTarget?.view.key ?? ""}`}
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              disabled={
                busy !== null ||
                (installTarget?.mode === "update" &&
                  installTarget.view.database.versioning === "pinned" &&
                  (newVersion.trim() === "" || newCommand.trim() === ""))
              }
              onClick={() => {
                if (!installTarget) return
                void runInstall(installTarget.view, installTarget.mode, values)
              }}
            >
              {busy !== null && <LoaderCircle className="animate-spin" />}
              Install
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setInstallTarget(null)}
            >
              Cancel
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmationDialog
        open={uninstallTarget !== null}
        onOpenChange={(open) => {
          if (!open) setUninstallTarget(null)
        }}
        title={
          uninstallTarget?.local &&
          uninstallTarget.database.versioning === "rolling"
            ? `Uninstall and delete ${label(uninstallTarget)}?`
            : `Uninstall ${uninstallTarget ? label(uninstallTarget) : "database"}?`
        }
        description={
          uninstallTarget?.local &&
          uninstallTarget.database.versioning === "rolling"
            ? "Deletes this dated snapshot and its bytes. The database will offer a fresh install of current data, not this version again."
            : "Deletes the installed bytes. Other tools share them and cannot run with this version until it is installed again."
        }
        confirmLabel={
          uninstallTarget?.local &&
          uninstallTarget.database.versioning === "rolling"
            ? "Uninstall and delete"
            : "Uninstall"
        }
        pending={busy !== null}
        onConfirm={() => {
          if (uninstallTarget) void uninstall(uninstallTarget)
        }}
      />
    </div>
  )
}
