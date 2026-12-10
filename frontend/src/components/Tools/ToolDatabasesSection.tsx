import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { LoaderCircle } from "lucide-react"
import { useEffect, useState } from "react"
import type {
  DatabasePublic,
  DatabaseVersionPublic,
  ToolDatabasePublic,
  ToolPublic,
} from "@/client"
import {
  attachToolDatabaseMutation,
  detachToolDatabaseMutation,
  installDatabaseVersionMutation,
  installToolDatabasesMutation,
  readDatabasesOptions,
  readToolByNameQueryKey,
  readToolDatabasesOptions,
  readToolDatabasesQueryKey,
  updateToolDatabaseMutation,
} from "@/client/@tanstack/react-query.gen"
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog"
import {
  isBusyStatus,
  latestInstalledVersion,
  STATUS_LABEL,
  STATUS_VARIANT,
  sizeLabel,
} from "@/components/Data/databaseFields"
import InstallVersionDialog from "@/components/Data/InstallVersionDialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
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
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

/**
 * The databases a tool mounts.
 *
 * An attachment names the database, not one version: runs use the newest
 * installed version unless the attachment pins one. Building, updating and
 * deleting versions stays in Admin > Databases; this panel only attaches,
 * pins, installs the version a run would use, and detaches.
 */
export default function ToolDatabasesSection({
  tool,
  canManage,
  canDetach = canManage,
  canReadDatabases = canManage,
  canInstallVersion = canManage,
}: {
  tool: ToolPublic
  canManage: boolean
  canDetach?: boolean
  canReadDatabases?: boolean
  /** Installing one version hits the databases router: databases:update. */
  canInstallVersion?: boolean
}) {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const [attachOpen, setAttachOpen] = useState(false)
  const [selectedDatabaseId, setSelectedDatabaseId] = useState("")
  const [mountName, setMountName] = useState("")
  const [required, setRequired] = useState(true)
  const [detachTarget, setDetachTarget] = useState<ToolDatabasePublic | null>(
    null,
  )
  const [installTarget, setInstallTarget] = useState<{
    row: ToolDatabasePublic
    version: DatabaseVersionPublic
  } | null>(null)

  const databasesQuery = useQuery({
    ...readToolDatabasesOptions({ path: { tool_id: tool.id } }),
    refetchInterval: (query) => {
      const rows = query.state.data
      return rows?.some((row) =>
        row.versions.some((version) => isBusyStatus(version.status)),
      )
        ? 3000
        : false
    },
  })
  const allDatabasesQuery = useQuery({
    ...readDatabasesOptions(),
    enabled: attachOpen && canReadDatabases,
  })

  const rows = databasesQuery.data ?? []
  const allDatabases: DatabasePublic[] = allDatabasesQuery.data ?? []
  const selectedDatabase = allDatabases.find(
    (database) => database.id === selectedDatabaseId,
  )

  useEffect(() => {
    if (!attachOpen) return
    if (allDatabases.some((database) => database.id === selectedDatabaseId)) {
      return
    }
    const first = allDatabases[0]
    if (!first) {
      setSelectedDatabaseId("")
      return
    }
    setSelectedDatabaseId(first.id)
    setMountName(first.name)
  }, [attachOpen, allDatabases, selectedDatabaseId])

  const invalidate = () => {
    void queryClient.invalidateQueries({
      queryKey: readToolDatabasesQueryKey({ path: { tool_id: tool.id } }),
    })
    // The tool itself carries its attachments, so the editor's copy has to
    // follow; otherwise the JSON editor would seed a stale list.
    void queryClient.invalidateQueries({
      queryKey: readToolByNameQueryKey({ path: { tool_name: tool.name } }),
    })
  }

  const attachMutation = useMutation({
    ...attachToolDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database attached", "success")
      setAttachOpen(false)
      invalidate()
    },
  })

  const updateMutation = useMutation({
    ...updateToolDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database updated", "success")
      invalidate()
    },
  })

  const detachMutation = useMutation({
    ...detachToolDatabaseMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database detached", "success")
      setDetachTarget(null)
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

  const installAllMutation = useMutation({
    ...installToolDatabasesMutation(),
    onError: (error) => handleError(error, showToast),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database install started", "success")
      invalidate()
    },
  })

  const missing = rows.filter(
    (row) => !row.resolved_version_id && row.versions.length > 0,
  )

  return (
    <Card className="rounded-md">
      <CardHeader>
        <CardTitle>Databases</CardTitle>
        <p className="text-sm text-muted-foreground">
          Mounted read-only at{" "}
          <code className="text-xs">/data/&lt;name&gt;</code>. Use{" "}
          <code className="text-xs">{"{{ database.path }}"}</code> when one
          database is attached, or{" "}
          <code className="text-xs">{"{{ databases['name'].path }}"}</code> when
          several are. A run uses each database&apos;s newest installed version
          unless you pin one here.{" "}
          <Link to="/admin/operations" className="underline">
            Manage databases in Admin
          </Link>
          .
        </p>
        {canManage && canReadDatabases && (
          <div className="col-start-2 row-span-2 row-start-1 flex items-start gap-2 self-start justify-self-end">
            {missing.length > 0 && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={installAllMutation.isPending}
                onClick={() =>
                  installAllMutation.mutate({ path: { tool_id: tool.id } })
                }
              >
                {installAllMutation.isPending && (
                  <LoaderCircle className="animate-spin" />
                )}
                Install missing ({missing.length})
              </Button>
            )}
            <Button type="button" size="sm" onClick={() => setAttachOpen(true)}>
              Attach database
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent>
        {databasesQuery.isLoading ? (
          <Skeleton className="h-16 w-full" />
        ) : databasesQuery.isError ? (
          <p className="text-sm text-destructive">
            Could not load this tool&apos;s databases.
          </p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No databases attached. Attach an existing database; create and
            update them in Admin &gt; Operations.
          </p>
        ) : (
          <div className="grid gap-3">
            {rows.map((row) => {
              const resolved = row.versions.find(
                (version) => version.id === row.resolved_version_id,
              )
              const pinned = row.default_version_id
                ? row.versions.find(
                    (version) => version.id === row.default_version_id,
                  )
                : undefined
              const installable = pinned ?? row.versions[0]
              const size = sizeLabel(resolved ?? pinned ?? {})
              return (
                <div key={row.name} className="rounded border p-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{row.name}</span>
                        <Badge variant="outline">{row.database_name}</Badge>
                        {row.required && (
                          <Badge variant="secondary">required</Badge>
                        )}
                        {resolved ? (
                          <Badge variant={STATUS_VARIANT[resolved.status]}>
                            v{resolved.version} ·{" "}
                            {STATUS_LABEL[resolved.status]}
                          </Badge>
                        ) : pinned ? (
                          <Badge variant={STATUS_VARIANT[pinned.status]}>
                            pinned v{pinned.version} ·{" "}
                            {STATUS_LABEL[pinned.status]}
                          </Badge>
                        ) : (
                          <Badge variant="outline">No installed version</Badge>
                        )}
                      </div>
                      {row.description && (
                        <p className="mt-1 text-sm text-muted-foreground">
                          {row.description}
                        </p>
                      )}
                      <p className="mt-1 text-xs text-muted-foreground">
                        {size ? `${size} · ` : ""}
                        mounted at /data/{row.name}
                        {row.versions.length === 0
                          ? " · no versions exist yet"
                          : ""}
                      </p>
                    </div>
                    {(canManage || canDetach) && (
                      <div className="flex shrink-0 flex-wrap items-center gap-2">
                        {canManage && row.versions.length > 0 && (
                          <Select
                            value={row.default_version_id ?? "latest"}
                            onValueChange={(value) =>
                              updateMutation.mutate({
                                path: { tool_id: tool.id, name: row.name },
                                body: {
                                  default_version_id:
                                    value === "latest" ? null : value,
                                },
                              })
                            }
                            disabled={updateMutation.isPending}
                          >
                            <SelectTrigger className="h-8 w-52">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="latest">
                                Latest installed
                                {latestInstalledVersion(row.versions)
                                  ? ` (v${latestInstalledVersion(row.versions)?.version})`
                                  : ""}
                              </SelectItem>
                              {row.versions.map((version) => (
                                <SelectItem key={version.id} value={version.id}>
                                  v{version.version} ·{" "}
                                  {STATUS_LABEL[version.status]}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        )}
                        {canInstallVersion &&
                        !resolved &&
                        installable &&
                        !isBusyStatus(installable.status) ? (
                          <Button
                            type="button"
                            size="sm"
                            disabled={installMutation.isPending}
                            onClick={() =>
                              setInstallTarget({ row, version: installable })
                            }
                          >
                            Install
                          </Button>
                        ) : null}
                        {canDetach && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() => setDetachTarget(row)}
                          >
                            Detach
                          </Button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </CardContent>

      <Dialog open={attachOpen} onOpenChange={setAttachOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Attach database</DialogTitle>
            <DialogDescription>
              The tool mounts every installed version under this name; runs use
              the newest unless you pin one afterwards.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <div>
              <Label htmlFor="database-select">Database</Label>
              <Select
                value={selectedDatabaseId}
                onValueChange={(value) => {
                  setSelectedDatabaseId(value)
                  const database = allDatabases.find(
                    (candidate) => candidate.id === value,
                  )
                  if (database) setMountName(database.name)
                }}
                disabled={
                  allDatabasesQuery.isLoading || allDatabases.length === 0
                }
              >
                <SelectTrigger id="database-select" className="mt-2 w-full">
                  <SelectValue placeholder="Choose a database" />
                </SelectTrigger>
                <SelectContent>
                  {allDatabases.map((database) => (
                    <SelectItem key={database.id} value={database.id}>
                      {database.name} ({database.versions.length} version
                      {database.versions.length === 1 ? "" : "s"})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {!allDatabasesQuery.isLoading && allDatabases.length === 0 && (
                <p className="mt-1 text-xs text-muted-foreground">
                  No databases yet; create one in Admin &gt; Operations.
                </p>
              )}
            </div>
            <div>
              <Label htmlFor="database-mount-name">Name in the command</Label>
              <Input
                id="database-mount-name"
                className="mt-2"
                value={mountName}
                onChange={(event) => setMountName(event.target.value)}
                placeholder="mlst-db"
              />
              <p className="mt-1 text-xs text-muted-foreground">
                Mounted at /data/{mountName.trim() || "<name>"}. Attaching an
                existing name updates that attachment.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Checkbox
                id="database-required"
                checked={required}
                onCheckedChange={(checked) => setRequired(checked === true)}
              />
              <Label htmlFor="database-required">Required before a run</Label>
            </div>
          </div>
          <DialogFooter>
            <Button
              type="button"
              onClick={() => {
                if (!selectedDatabase || !mountName.trim()) return
                attachMutation.mutate({
                  path: { tool_id: tool.id },
                  body: {
                    name: mountName.trim(),
                    database_id: selectedDatabase.id,
                    required,
                  },
                })
              }}
              disabled={
                attachMutation.isPending ||
                !selectedDatabase ||
                !mountName.trim()
              }
            >
              {attachMutation.isPending && (
                <LoaderCircle className="animate-spin" />
              )}
              Attach
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setAttachOpen(false)}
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
        title={`Install ${installTarget?.row.database_name ?? "database"} v${installTarget?.version.version ?? ""}`}
        vars={installTarget?.version.install_vars ?? []}
        pending={installMutation.isPending}
        onInstall={(values) => {
          if (!installTarget) return
          installMutation.mutate({
            path: {
              database_id: installTarget.row.database_id,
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
        title={`Detach ${detachTarget?.name ?? "database"}?`}
        description="The installed versions stay on disk and other tools keep using them; this tool will no longer mount the database."
        confirmLabel="Detach"
        confirmVariant="destructive"
        pending={detachMutation.isPending}
        onConfirm={() => {
          if (!detachTarget) return
          detachMutation.mutate({
            path: { tool_id: tool.id, name: detachTarget.name },
          })
        }}
      />
    </Card>
  )
}
