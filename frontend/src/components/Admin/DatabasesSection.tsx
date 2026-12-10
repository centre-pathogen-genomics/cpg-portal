import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { LoaderCircle, Plus, Trash2 } from "lucide-react"
import { useState } from "react"
import type {
  DatabasePublic,
  DatabaseTool,
  DatabaseVersionPublic,
  InstallVar,
  Versioning,
} from "@/client"
import {
  createDatabaseMutation,
  createDatabaseVersionMutation,
  deleteDatabaseMutation,
  deleteDatabaseVersionMutation,
  detachToolDatabaseMutation,
  installDatabaseVersionMutation,
  readDatabasesOptions,
  readDatabasesQueryKey,
  readToolByNameQueryKey,
  readToolDatabasesQueryKey,
  uninstallDatabaseVersionMutation,
  updateDatabaseMutation,
} from "@/client/@tanstack/react-query.gen"
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog"
import {
  cleanInstallVars,
  InstallValuesFields,
  InstallVarsEditor,
  isBusyStatus,
  STATUS_LABEL,
  STATUS_VARIANT,
  sizeLabel,
} from "@/components/Data/databaseFields"
import InstallVersionDialog from "@/components/Data/InstallVersionDialog"
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { hasPermission } from "@/lib/permissions"
import { handleError, humanReadableDateTime } from "@/utils"

type DatabaseForm = {
  name: string
  description: string
  installCommand: string
  sizeBytes: string
  updateIntervalDays: string
  versioning: Versioning
  installVars: InstallVar[]
}

const EMPTY_FORM: DatabaseForm = {
  name: "",
  description: "",
  installCommand: "",
  sizeBytes: "",
  updateIntervalDays: "",
  versioning: "rolling",
  installVars: [],
}

type VersionTarget = {
  database: DatabasePublic
  version: DatabaseVersionPublic
}

/**
 * Database management for administrators.
 *
 * A database is the stable identity; its versions are immutable snapshots.
 * Tools attach the database, so a new installed version becomes available to
 * them without re-attaching anything. This panel owns the whole lifecycle:
 * define the build template, add and install versions, uninstall and delete
 * them, and see which tools mount the database.
 */
export default function DatabasesSection() {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const canCreate = hasPermission(user, "databases:create")
  const canUpdate = hasPermission(user, "databases:update")
  const canDelete = hasPermission(user, "databases:delete")
  const canEditTools = hasPermission(user, "tools:update")
  const canDetach = hasPermission(user, "tools:delete")
  const [createOpen, setCreateOpen] = useState(false)
  const [createForm, setCreateForm] = useState<DatabaseForm>(EMPTY_FORM)
  const [editTarget, setEditTarget] = useState<DatabasePublic | null>(null)
  const [editForm, setEditForm] = useState<DatabaseForm>(EMPTY_FORM)
  const [versionTarget, setVersionTarget] = useState<DatabasePublic | null>(
    null,
  )
  const [versionLabel, setVersionLabel] = useState("")
  const [versionCommand, setVersionCommand] = useState("")
  const [versionSize, setVersionSize] = useState("")
  const [versionValues, setVersionValues] = useState<Record<string, string>>({})
  const [installTarget, setInstallTarget] = useState<VersionTarget | null>(null)
  const [uninstallTarget, setUninstallTarget] = useState<VersionTarget | null>(
    null,
  )
  const [deleteVersionTarget, setDeleteVersionTarget] =
    useState<VersionTarget | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<DatabasePublic | null>(null)
  const [detachTarget, setDetachTarget] = useState<DatabaseTool | null>(null)

  const databasesQuery = useQuery({
    ...readDatabasesOptions(),
    refetchInterval: (query) => {
      const databases = query.state.data
      return databases?.some((database) =>
        database.versions.some((version) => isBusyStatus(version.status)),
      )
        ? 3000
        : false
    },
  })
  const databases = databasesQuery.data ?? []

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: readDatabasesQueryKey() })
  }

  const createMutation = useMutation({
    ...createDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: (database) => {
      showToast("Success", `Created ${database.name}`, "success")
      setCreateOpen(false)
      setCreateForm(EMPTY_FORM)
      invalidate()
    },
  })

  const updateMutation = useMutation({
    ...updateDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: (database) => {
      showToast("Success", `Updated ${database.name}`, "success")
      setEditTarget(null)
      invalidate()
    },
  })

  const versionMutation = useMutation({
    ...createDatabaseVersionMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: (version) => {
      showToast(
        "Success",
        `Added v${version.version}; it is installing now`,
        "success",
      )
      setVersionTarget(null)
      setVersionValues({})
      invalidate()
    },
  })

  const installMutation = useMutation({
    ...installDatabaseVersionMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database install started", "success")
      setInstallTarget(null)
      invalidate()
    },
  })

  const uninstallMutation = useMutation({
    ...uninstallDatabaseVersionMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database uninstalled", "success")
      setUninstallTarget(null)
      invalidate()
    },
  })

  const deleteVersionMutation = useMutation({
    ...deleteDatabaseVersionMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database version deleted", "success")
      setDeleteVersionTarget(null)
      invalidate()
    },
  })

  const deleteMutation = useMutation({
    ...deleteDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database deleted", "success")
      setDeleteTarget(null)
      invalidate()
    },
  })

  const detachMutation = useMutation({
    ...detachToolDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Tool detached", "success")
      if (detachTarget) {
        void queryClient.invalidateQueries({
          queryKey: readToolDatabasesQueryKey({
            path: { tool_id: detachTarget.tool_id },
          }),
        })
        void queryClient.invalidateQueries({
          queryKey: readToolByNameQueryKey({
            path: { tool_name: detachTarget.tool_name },
          }),
        })
      }
      setDetachTarget(null)
      invalidate()
    },
  })

  const bodyFromForm = (form: DatabaseForm) => ({
    description: form.description.trim() || null,
    install_command: form.installCommand.trim(),
    size_bytes: form.sizeBytes ? Number(form.sizeBytes) : null,
    update_interval_days: form.updateIntervalDays
      ? Number(form.updateIntervalDays)
      : null,
    versioning: form.versioning,
    install_vars: cleanInstallVars(form.installVars),
  })

  const openVersionDialog = (database: DatabasePublic) => {
    setVersionTarget(database)
    setVersionLabel("")
    setVersionCommand(database.install_command)
    setVersionSize(database.size_bytes ? String(database.size_bytes) : "")
    setVersionValues({})
  }

  const createDatabase = () => {
    if (!createForm.name.trim() || !createForm.installCommand.trim()) return
    createMutation.mutate({
      body: {
        name: createForm.name.trim(),
        ...bodyFromForm(createForm),
      },
    })
  }

  const saveDatabase = () => {
    if (!editTarget || !editForm.installCommand.trim()) return
    updateMutation.mutate({
      path: { database_id: editTarget.id },
      body: bodyFromForm(editForm),
    })
  }

  const addVersion = () => {
    if (!versionTarget || !versionCommand.trim()) return
    if (versionTarget.versioning === "pinned" && !versionLabel.trim()) return
    versionMutation.mutate({
      path: { database_id: versionTarget.id },
      body: {
        version: versionLabel.trim() || null,
        install_command: versionCommand.trim(),
        size_bytes: versionSize ? Number(versionSize) : null,
        install: true,
        vars: versionValues,
      },
    })
  }

  return (
    <Card className="gap-0 rounded border-border py-0 shadow-sm">
      <CardHeader className="pt-6">
        <CardTitle>Databases</CardTitle>
        <p className="text-sm text-muted-foreground">
          A database is a named dataset; each version is an immutable snapshot.
          Tools attach the database and use its newest installed version, so a
          new snapshot rolls out without touching every tool.
        </p>
        <div className="col-start-2 row-span-2 row-start-1 self-start justify-self-end">
          {canCreate && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setCreateOpen(true)}
            >
              <Plus />
              New database
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="pb-6">
        {databasesQuery.isLoading ? (
          <Skeleton className="h-16 w-full" />
        ) : databasesQuery.isError ? (
          <p className="text-sm text-destructive">Could not load databases.</p>
        ) : databases.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No databases yet. Create one, then attach it from a tool&apos;s
            Inputs tab.
          </p>
        ) : (
          <Accordion type="multiple" className="grid gap-3">
            {databases.map((database) => {
              const installed = database.versions.filter(
                (version) => version.status === "installed",
              ).length
              const busy = database.versions.some((version) =>
                isBusyStatus(version.status),
              )
              return (
                <AccordionItem
                  key={database.id}
                  value={database.id}
                  className="rounded-md border border-b last:border-b"
                >
                  <AccordionTrigger className="px-3 py-3 hover:no-underline">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold">{database.name}</span>
                      <Badge variant="outline">
                        {database.versioning === "rolling"
                          ? "Rolling"
                          : "Pinned"}
                      </Badge>
                      <Badge variant="outline">
                        {database.versions.length} version
                        {database.versions.length === 1 ? "" : "s"}
                      </Badge>
                      <span className="text-xs text-muted-foreground">
                        {installed} installed
                      </span>
                      {database.is_stale && (
                        <Badge variant="destructive">Stale</Badge>
                      )}
                      {database.tools.length > 0 && (
                        <span className="text-xs text-muted-foreground">
                          {database.tools.length} tool
                          {database.tools.length === 1 ? "" : "s"}
                        </span>
                      )}
                    </div>
                  </AccordionTrigger>
                  <AccordionContent className="pb-0">
                    <div className="border-t p-3">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0">
                          {database.description && (
                            <p className="text-sm text-muted-foreground">
                              {database.description}
                            </p>
                          )}
                          <p className="mt-1 text-xs text-muted-foreground">
                            {database.versioning === "rolling"
                              ? "No upstream version: each update installs a dated snapshot."
                              : "Upstream versions: add a version with its label and source."}
                            {database.update_interval_days
                              ? ` Expect an update every ${database.update_interval_days} days.`
                              : ""}
                          </p>
                          <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            {database.tools.length === 0 ? (
                              <span className="text-xs text-muted-foreground">
                                Not attached to any tool.
                              </span>
                            ) : (
                              database.tools.map((attachment) => (
                                <span
                                  key={`${attachment.tool_id}-${attachment.mount_name}`}
                                  className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs"
                                >
                                  {canEditTools ? (
                                    <Link
                                      to="/tools/$name/edit"
                                      params={{ name: attachment.tool_name }}
                                      search={{
                                        version: attachment.tool_version,
                                      }}
                                      className="font-medium hover:underline"
                                    >
                                      {attachment.tool_name}
                                      {attachment.tool_version
                                        ? ` v${attachment.tool_version}`
                                        : ""}
                                    </Link>
                                  ) : (
                                    <span className="font-medium">
                                      {attachment.tool_name}
                                      {attachment.tool_version
                                        ? ` v${attachment.tool_version}`
                                        : ""}
                                    </span>
                                  )}
                                  <span className="text-muted-foreground">
                                    /data/{attachment.mount_name}
                                  </span>
                                  {canDetach && (
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="ghost"
                                      className="h-6 px-1 text-xs text-destructive hover:text-destructive"
                                      disabled={detachMutation.isPending}
                                      onClick={() =>
                                        setDetachTarget(attachment)
                                      }
                                    >
                                      Detach
                                    </Button>
                                  )}
                                </span>
                              ))
                            )}
                          </div>
                        </div>
                        <div className="flex shrink-0 flex-wrap items-center gap-2">
                          {canCreate && (
                            <Button
                              type="button"
                              size="sm"
                              disabled={busy}
                              title={
                                busy
                                  ? "Wait for the current install to finish"
                                  : undefined
                              }
                              onClick={() => openVersionDialog(database)}
                            >
                              {database.versioning === "rolling"
                                ? "Update to latest"
                                : "Add version"}
                            </Button>
                          )}
                          {canUpdate && (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={() => {
                                setEditForm({
                                  name: database.name,
                                  description: database.description ?? "",
                                  installCommand: database.install_command,
                                  sizeBytes: database.size_bytes
                                    ? String(database.size_bytes)
                                    : "",
                                  updateIntervalDays:
                                    database.update_interval_days
                                      ? String(database.update_interval_days)
                                      : "",
                                  versioning: database.versioning,
                                  installVars: database.install_vars ?? [],
                                })
                                setEditTarget(database)
                              }}
                            >
                              Edit
                            </Button>
                          )}
                          {canDelete &&
                            database.tools.length === 0 &&
                            !database.versions.some(
                              (version) =>
                                version.status === "installed" ||
                                isBusyStatus(version.status),
                            ) && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={deleteMutation.isPending}
                                onClick={() => setDeleteTarget(database)}
                              >
                                <Trash2 />
                                Delete
                              </Button>
                            )}
                        </div>
                      </div>

                      <div className="mt-3 divide-y border-t">
                        {database.versions.length === 0 ? (
                          <p className="py-3 text-sm text-muted-foreground">
                            No versions yet.{" "}
                            {database.versioning === "rolling"
                              ? "Update to latest"
                              : "Add version"}{" "}
                            installs the first snapshot.
                          </p>
                        ) : (
                          database.versions.map((version) => {
                            const versionBusy = isBusyStatus(version.status)
                            const size = sizeLabel(version)
                            return (
                              <div key={version.id} className="py-3">
                                <div className="flex flex-wrap items-center justify-between gap-3">
                                  <div className="min-w-0">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <Badge variant="outline">
                                        v{version.version}
                                      </Badge>
                                      <Badge
                                        variant={STATUS_VARIANT[version.status]}
                                      >
                                        {STATUS_LABEL[version.status]}
                                      </Badge>
                                      {size && (
                                        <span className="text-xs text-muted-foreground">
                                          {size}
                                        </span>
                                      )}
                                      {version.installed_at && (
                                        <span className="text-xs text-muted-foreground">
                                          installed{" "}
                                          {humanReadableDateTime(
                                            version.installed_at,
                                          )}
                                        </span>
                                      )}
                                    </div>
                                  </div>
                                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                                    {versionBusy ? (
                                      <span className="flex items-center gap-1 text-sm text-muted-foreground">
                                        <LoaderCircle className="size-4 animate-spin" />
                                        {STATUS_LABEL[version.status]}
                                      </span>
                                    ) : version.status === "installed" ? (
                                      canUpdate && (
                                        <Button
                                          type="button"
                                          size="sm"
                                          variant="outline"
                                          disabled={uninstallMutation.isPending}
                                          onClick={() =>
                                            setUninstallTarget({
                                              database,
                                              version,
                                            })
                                          }
                                        >
                                          {database.versioning === "rolling"
                                            ? "Uninstall and delete"
                                            : "Uninstall"}
                                        </Button>
                                      )
                                    ) : (
                                      canUpdate && (
                                        <Button
                                          type="button"
                                          size="sm"
                                          disabled={installMutation.isPending}
                                          onClick={() =>
                                            setInstallTarget({
                                              database,
                                              version,
                                            })
                                          }
                                        >
                                          Install
                                        </Button>
                                      )
                                    )}
                                    {canDelete &&
                                      !versionBusy &&
                                      version.status !== "installed" && (
                                        <Button
                                          type="button"
                                          size="sm"
                                          variant="outline"
                                          disabled={
                                            deleteVersionMutation.isPending
                                          }
                                          onClick={() =>
                                            setDeleteVersionTarget({
                                              database,
                                              version,
                                            })
                                          }
                                        >
                                          <Trash2 />
                                          Delete
                                        </Button>
                                      )}
                                  </div>
                                </div>
                                <details className="mt-2">
                                  <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
                                    {version.installation_log
                                      ? "Command and installation log"
                                      : "Command"}
                                  </summary>
                                  <pre className="mt-2 rounded-md bg-muted p-3 font-mono text-xs whitespace-pre-wrap break-words">
                                    {version.install_command}
                                  </pre>
                                  {version.installation_log && (
                                    <>
                                      <p className="mt-3 text-xs font-medium text-muted-foreground">
                                        Installation log
                                      </p>
                                      <pre className="mt-1 max-h-64 overflow-auto rounded-md bg-muted p-3 text-xs whitespace-pre-wrap break-words">
                                        {version.installation_log}
                                      </pre>
                                    </>
                                  )}
                                </details>
                              </div>
                            )
                          })
                        )}
                      </div>
                    </div>
                  </AccordionContent>
                </AccordionItem>
              )
            })}
          </Accordion>
        )}
      </CardContent>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-x-hidden overflow-y-auto sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>New database</DialogTitle>
            <DialogDescription>
              Define how to build the database once. Every tool that attaches it
              shares its installed versions.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div>
                <Label htmlFor="new-database-name">Name</Label>
                <Input
                  id="new-database-name"
                  className="mt-2"
                  value={createForm.name}
                  onChange={(event) =>
                    setCreateForm((current) => ({
                      ...current,
                      name: event.target.value,
                    }))
                  }
                  placeholder="kraken2-pluspf"
                />
              </div>
              <div>
                <Label htmlFor="new-database-versioning">Versioning</Label>
                <Select
                  value={createForm.versioning}
                  onValueChange={(value) =>
                    setCreateForm((current) => ({
                      ...current,
                      versioning: value as Versioning,
                    }))
                  }
                >
                  <SelectTrigger
                    id="new-database-versioning"
                    className="mt-2 w-full min-w-0"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="rolling">
                      Rolling: dated snapshots
                    </SelectItem>
                    <SelectItem value="pinned">
                      Pinned: named upstream versions
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            <p className="-mt-2 text-xs text-muted-foreground">
              Rolling suits GISAID extracts and MLST snapshots, where each build
              is dated. Pinned suits a Kraken tarball whose filename carries the
              release name.
            </p>
            <div>
              <Label htmlFor="new-database-description">Description</Label>
              <Input
                id="new-database-description"
                className="mt-2"
                value={createForm.description}
                onChange={(event) =>
                  setCreateForm((current) => ({
                    ...current,
                    description: event.target.value,
                  }))
                }
              />
            </div>
            <div>
              <Label htmlFor="new-database-command">Install command</Label>
              <Textarea
                id="new-database-command"
                className="mt-2 min-h-28 font-mono text-sm"
                value={createForm.installCommand}
                onChange={(event) =>
                  setCreateForm((current) => ({
                    ...current,
                    installCommand: event.target.value,
                  }))
                }
                placeholder={'mkdir -p "$CPG_DATA_DIR" && ...'}
              />
              <p className="mt-1 text-xs text-muted-foreground">
                Runs with <code>$CPG_DATA_DIR</code> as the empty output
                directory and <code>$CPG_DATA_VERSION</code> set. Write only
                there.
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div>
                <Label htmlFor="new-database-size">
                  Expected size in bytes
                </Label>
                <Input
                  id="new-database-size"
                  className="mt-2"
                  type="number"
                  min={0}
                  value={createForm.sizeBytes}
                  onChange={(event) =>
                    setCreateForm((current) => ({
                      ...current,
                      sizeBytes: event.target.value,
                    }))
                  }
                />
              </div>
              <div>
                <Label htmlFor="new-database-interval">
                  Update every (days)
                </Label>
                <Input
                  id="new-database-interval"
                  className="mt-2"
                  type="number"
                  min={0}
                  value={createForm.updateIntervalDays}
                  onChange={(event) =>
                    setCreateForm((current) => ({
                      ...current,
                      updateIntervalDays: event.target.value,
                    }))
                  }
                  placeholder="Optional"
                />
              </div>
            </div>
            <InstallVarsEditor
              vars={createForm.installVars}
              onChange={(installVars) =>
                setCreateForm((current) => ({ ...current, installVars }))
              }
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              onClick={createDatabase}
              disabled={
                createMutation.isPending ||
                !createForm.name.trim() ||
                !createForm.installCommand.trim()
              }
            >
              {createMutation.isPending && (
                <LoaderCircle className="animate-spin" />
              )}
              Create
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setCreateOpen(false)}
            >
              Cancel
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={editTarget !== null}
        onOpenChange={(open) => {
          if (!open) setEditTarget(null)
        }}
      >
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-x-hidden overflow-y-auto sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Edit {editTarget?.name}</DialogTitle>
            <DialogDescription>
              The template applies to versions created from now on; installed
              versions keep the command they were built with.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div>
                <Label htmlFor="edit-database-versioning">Versioning</Label>
                <Select
                  value={editForm.versioning}
                  onValueChange={(value) =>
                    setEditForm((current) => ({
                      ...current,
                      versioning: value as Versioning,
                    }))
                  }
                >
                  <SelectTrigger
                    id="edit-database-versioning"
                    className="mt-2 w-full min-w-0"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="rolling">
                      Rolling: dated snapshots
                    </SelectItem>
                    <SelectItem value="pinned">
                      Pinned: named upstream versions
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label htmlFor="edit-database-interval">
                  Update every (days)
                </Label>
                <Input
                  id="edit-database-interval"
                  className="mt-2"
                  type="number"
                  min={0}
                  value={editForm.updateIntervalDays}
                  onChange={(event) =>
                    setEditForm((current) => ({
                      ...current,
                      updateIntervalDays: event.target.value,
                    }))
                  }
                />
              </div>
            </div>
            <div>
              <Label htmlFor="edit-database-description">Description</Label>
              <Input
                id="edit-database-description"
                className="mt-2"
                value={editForm.description}
                onChange={(event) =>
                  setEditForm((current) => ({
                    ...current,
                    description: event.target.value,
                  }))
                }
              />
            </div>
            <div>
              <Label htmlFor="edit-database-command">Install command</Label>
              <Textarea
                id="edit-database-command"
                className="mt-2 min-h-28 font-mono text-sm"
                value={editForm.installCommand}
                onChange={(event) =>
                  setEditForm((current) => ({
                    ...current,
                    installCommand: event.target.value,
                  }))
                }
              />
            </div>
            <div>
              <Label htmlFor="edit-database-size">Expected size in bytes</Label>
              <Input
                id="edit-database-size"
                className="mt-2"
                type="number"
                min={0}
                value={editForm.sizeBytes}
                onChange={(event) =>
                  setEditForm((current) => ({
                    ...current,
                    sizeBytes: event.target.value,
                  }))
                }
              />
            </div>
            <InstallVarsEditor
              vars={editForm.installVars}
              onChange={(installVars) =>
                setEditForm((current) => ({ ...current, installVars }))
              }
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              onClick={saveDatabase}
              disabled={
                updateMutation.isPending || !editForm.installCommand.trim()
              }
            >
              {updateMutation.isPending && (
                <LoaderCircle className="animate-spin" />
              )}
              Save
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setEditTarget(null)}
            >
              Cancel
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={versionTarget !== null}
        onOpenChange={(open) => {
          if (!open) {
            setVersionTarget(null)
            setVersionValues({})
          }
        }}
      >
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-x-hidden overflow-y-auto sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>
              {versionTarget?.versioning === "rolling"
                ? `Update ${versionTarget?.name} to the latest snapshot`
                : `Add a version of ${versionTarget?.name}`}
            </DialogTitle>
            <DialogDescription>
              {versionTarget?.versioning === "rolling"
                ? "Runs the install command again and publishes a new dated version. Runs switch to it as soon as it finishes installing."
                : "Give the upstream version and the command for that snapshot, usually a new tarball URL. Runs switch to it as soon as it finishes installing."}
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <div>
              <Label htmlFor="new-version-label">
                Version
                {versionTarget?.versioning === "pinned" ? " *" : ""}
              </Label>
              <Input
                id="new-version-label"
                className="mt-2"
                value={versionLabel}
                onChange={(event) => setVersionLabel(event.target.value)}
                placeholder={
                  versionTarget?.versioning === "rolling"
                    ? "Auto: UTC date and time"
                    : "20260626"
                }
              />
              {versionTarget?.versioning === "rolling" && (
                <p className="mt-1 text-xs text-muted-foreground">
                  Leave blank for a UTC timestamp such as{" "}
                  <code>20261201.120000</code>.
                </p>
              )}
            </div>
            <div>
              <Label htmlFor="new-version-command">Install command</Label>
              <Textarea
                id="new-version-command"
                className="mt-2 min-h-28 font-mono text-sm"
                value={versionCommand}
                onChange={(event) => setVersionCommand(event.target.value)}
              />
              <p className="mt-1 text-xs text-muted-foreground">
                Prefilled from the database template. Change it here for a
                version that fetches something else.
              </p>
            </div>
            <div>
              <Label htmlFor="new-version-size">Expected size in bytes</Label>
              <Input
                id="new-version-size"
                className="mt-2"
                type="number"
                min={0}
                value={versionSize}
                onChange={(event) => setVersionSize(event.target.value)}
              />
            </div>
            <InstallValuesFields
              vars={versionTarget?.install_vars ?? []}
              values={versionValues}
              onChange={setVersionValues}
              idPrefix="new-version"
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              onClick={addVersion}
              disabled={
                versionMutation.isPending ||
                !versionCommand.trim() ||
                (versionTarget?.versioning === "pinned" && !versionLabel.trim())
              }
            >
              {versionMutation.isPending && (
                <LoaderCircle className="animate-spin" />
              )}
              Install
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setVersionTarget(null)}
            >
              Cancel
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <InstallVersionDialog
        open={installTarget !== null}
        onOpenChange={(open) => {
          if (!open) setInstallTarget(null)
        }}
        title={`Install ${installTarget?.database.name ?? "database"} v${installTarget?.version.version ?? ""}`}
        vars={installTarget?.version.install_vars ?? []}
        pending={installMutation.isPending}
        onInstall={(values) => {
          if (!installTarget) return
          installMutation.mutate({
            path: {
              database_id: installTarget.database.id,
              version_id: installTarget.version.id,
            },
            body: { vars: values },
          })
        }}
      />

      <ConfirmationDialog
        open={detachTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDetachTarget(null)
        }}
        title={`Detach ${detachTarget?.tool_name ?? "tool"} from ${detachTarget?.mount_name ?? "database"}?`}
        description="The installed versions stay on disk and other tools keep using them; this tool will no longer mount the database."
        confirmLabel="Detach"
        pending={detachMutation.isPending}
        onConfirm={() => {
          if (!detachTarget) return
          detachMutation.mutate({
            path: {
              tool_id: detachTarget.tool_id,
              name: detachTarget.mount_name,
            },
          })
        }}
      />

      <ConfirmationDialog
        open={uninstallTarget !== null}
        onOpenChange={(open) => {
          if (!open) setUninstallTarget(null)
        }}
        title={
          uninstallTarget?.database.versioning === "rolling"
            ? `Uninstall and delete ${uninstallTarget?.database.name ?? "database"} v${uninstallTarget?.version.version ?? ""}?`
            : `Uninstall ${uninstallTarget?.database.name ?? "database"} v${uninstallTarget?.version.version ?? ""}?`
        }
        description={
          uninstallTarget?.database.versioning === "rolling"
            ? "Deletes the installed bytes and this dated version. A rolling database cannot be reinstalled under the same label; the next update creates a new snapshot."
            : "Deletes the installed bytes from disk. Runs that resolve to this version cannot start until it is installed again."
        }
        confirmLabel={
          uninstallTarget?.database.versioning === "rolling"
            ? "Uninstall and delete"
            : "Uninstall"
        }
        pending={uninstallMutation.isPending}
        onConfirm={() => {
          if (!uninstallTarget) return
          uninstallMutation.mutate({
            path: {
              database_id: uninstallTarget.database.id,
              version_id: uninstallTarget.version.id,
            },
          })
        }}
      />

      <ConfirmationDialog
        open={deleteVersionTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteVersionTarget(null)
        }}
        title={`Delete ${deleteVersionTarget?.database.name ?? "database"} v${deleteVersionTarget?.version.version ?? ""}?`}
        description="Removes the version definition and any leftover bytes. Installed versions have to be uninstalled first."
        confirmLabel="Delete"
        pending={deleteVersionMutation.isPending}
        onConfirm={() => {
          if (!deleteVersionTarget) return
          deleteVersionMutation.mutate({
            path: {
              database_id: deleteVersionTarget.database.id,
              version_id: deleteVersionTarget.version.id,
            },
          })
        }}
      />

      <ConfirmationDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null)
        }}
        title={`Delete ${deleteTarget?.name ?? "database"}?`}
        description="Removes the database and every version record. It has no versions and no tool attaches it."
        confirmLabel="Delete"
        pending={deleteMutation.isPending}
        onConfirm={() => {
          if (!deleteTarget) return
          deleteMutation.mutate({
            path: { database_id: deleteTarget.id },
          })
        }}
      />
    </Card>
  )
}
