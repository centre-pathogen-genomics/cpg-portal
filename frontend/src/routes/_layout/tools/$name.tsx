import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  createFileRoute,
  Link as RouterLink,
  useNavigate,
} from "@tanstack/react-router"
import { ChevronDown, Database, LoaderCircle, Pencil } from "lucide-react"
import { useEffect, useState } from "react"
import {
  isBusyStatus,
  STATUS_LABEL,
  STATUS_VARIANT,
} from "@/components/Data/databaseFields"
import InstallVersionDialog from "@/components/Data/InstallVersionDialog"
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion"
import { Badge as UiBadge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import type {
  DatabaseVersionPublic,
  ToolDatabasePublic,
  ToolPublic,
  UserPublic,
} from "../../../client"
import {
  disableLlmSummaryMutation,
  disableToolMutation,
  enableLlmSummaryMutation,
  enableToolMutation,
  getToolDetailStatsOptions,
  installDatabaseVersionMutation,
  installToolDatabasesMutation,
  installToolMutation,
  readRunOptions,
  readToolByNameOptions,
  readToolByNameQueryKey,
  readToolDatabasesOptions,
  readToolDatabasesQueryKey,
  readToolVersionsOptions,
  readUserMeQueryKey,
  uninstallToolMutation,
  updateToolPostInstallMutation,
} from "../../../client/@tanstack/react-query.gen"
import CodeBlock from "../../../components/Common/CodeBlock"
import { ConfirmationDialog } from "../../../components/Common/ConfirmationDialog"
import Badge from "../../../components/Tools/badges/Badge"
import GitHubBadge from "../../../components/Tools/badges/GitHubBadge"
import CreateVersionButton from "../../../components/Tools/CreateVersionButton"
import FavouriteButton from "../../../components/Tools/FavouriteButton"
import RunLocallyButton from "../../../components/Tools/RunLocallyButton"
import RunToolForm from "../../../components/Tools/RunToolForm"
import ToolVersionsAdmin from "../../../components/Tools/ToolVersionsAdmin"
import useAuth from "../../../hooks/useAuth"
import useCustomToast from "../../../hooks/useCustomToast"
import { hasPermission } from "../../../lib/permissions"
import {
  forgetVersion,
  getLastVersion,
  rememberVersion,
} from "../../../lib/version_preference"

export const Route = createFileRoute("/_layout/tools/$name")({
  // The plain name path shows the default version of the stack.
  component: () => <Tool />,
  // Reuse Settings sends the source run to prefill this form from. The
  // key stays optional so links to this page need no search object.
  validateSearch: (
    search: Record<string, unknown>,
  ): { rerun?: string; version?: string } => ({
    rerun: typeof search.rerun === "string" ? search.rerun : undefined,
    // The version picked in the dropdown, which is how a named version is
    // loaded through this one route.
    version: typeof search.version === "string" ? search.version : undefined,
  }),
  head: (context) => ({
    meta: [
      {
        name: "description",
        content: `Run and configure ${(context.params as { name: string }).name} in the CPG Portal`,
      },
      { title: `${(context.params as { name: string }).name} | CPG Portal` },
    ],
  }),
})

function ToolToggle({
  tool,
  kind,
}: {
  tool: ToolPublic
  kind: "tool" | "summary"
}) {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const initial = kind === "tool" ? tool.enabled : tool.llm_summary_enabled
  const [enabled, setEnabled] = useState(initial)
  const enable = useMutation({
    ...(kind === "tool" ? enableToolMutation() : enableLlmSummaryMutation()),
    onError: () =>
      showToast(
        "Error",
        `Could not enable ${kind === "tool" ? "tool" : "AI Summary"}`,
        "error",
      ),
    onSuccess: () => {
      setEnabled(true)
      queryClient.invalidateQueries({
        queryKey: readToolByNameQueryKey({ path: { tool_name: tool.name } }),
      })
    },
  })
  const disable = useMutation({
    ...(kind === "tool" ? disableToolMutation() : disableLlmSummaryMutation()),
    onError: () =>
      showToast(
        "Error",
        `Could not disable ${kind === "tool" ? "tool" : "AI Summary"}`,
        "error",
      ),
    onSuccess: () => {
      setEnabled(false)
      queryClient.invalidateQueries({
        queryKey: readToolByNameQueryKey({ path: { tool_name: tool.name } }),
      })
    },
  })
  const id = `enable-${kind}`
  return (
    <div className="flex items-center gap-2">
      <Switch
        id={id}
        checked={enabled}
        onCheckedChange={(checked) =>
          (checked ? enable : disable).mutate({ path: { tool_id: tool.id } })
        }
      />
      <Label htmlFor={id}>
        {kind === "tool"
          ? `Tool ${enabled ? "Enabled" : "Disabled"}`
          : `AI Summary ${enabled ? "Enabled" : "Disabled"}`}
      </Label>
    </div>
  )
}

function ToolDatabasesInstallControls({
  tool,
  rows,
  canInstallVersion,
}: {
  tool: ToolPublic
  rows: ToolDatabasePublic[]
  /** Installing one version hits the databases router: databases:update. */
  canInstallVersion: boolean
}) {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const [target, setTarget] = useState<{
    row: ToolDatabasePublic
    version: DatabaseVersionPublic
  } | null>(null)

  const invalidate = () => {
    void queryClient.invalidateQueries({
      queryKey: readToolDatabasesQueryKey({ path: { tool_id: tool.id } }),
    })
    void queryClient.invalidateQueries({
      queryKey: readToolByNameQueryKey({ path: { tool_name: tool.name } }),
    })
  }

  const installMutation = useMutation({
    ...installDatabaseVersionMutation(),
    onError: ({ message }) =>
      showToast("Error", message || "Could not install database", "error"),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database install queued", "success")
      setTarget(null)
      invalidate()
    },
  })

  const installAllMutation = useMutation({
    ...installToolDatabasesMutation(),
    onError: ({ message }) =>
      showToast("Error", message || "Could not install databases", "error"),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Database install queued", "success")
      invalidate()
    },
  })

  const missing = rows.filter(
    (row) => !row.resolved_version_id && row.versions.length > 0,
  )
  if (rows.length === 0) return null

  return (
    <div className="mb-4">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-sm font-semibold">Databases</h3>
        {missing.length > 1 && (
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
            <Database />
            Install missing ({missing.length})
          </Button>
        )}
      </div>
      <div className="grid gap-2">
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
          return (
            <div
              key={row.name}
              className="flex flex-wrap items-center justify-between gap-2 rounded border p-2"
            >
              <div className="flex min-w-0 flex-wrap items-center gap-2 text-sm">
                <span className="font-medium">{row.name}</span>
                <span className="text-muted-foreground">
                  {row.database_name}
                </span>
                {resolved ? (
                  <UiBadge variant={STATUS_VARIANT[resolved.status]}>
                    v{resolved.version} · {STATUS_LABEL[resolved.status]}
                  </UiBadge>
                ) : pinned ? (
                  <UiBadge variant={STATUS_VARIANT[pinned.status]}>
                    pinned v{pinned.version} · {STATUS_LABEL[pinned.status]}
                  </UiBadge>
                ) : (
                  <UiBadge variant="outline">
                    {row.versions.length === 0
                      ? "No versions yet"
                      : "No installed version"}
                  </UiBadge>
                )}
                {row.required && (
                  <UiBadge variant="secondary">required</UiBadge>
                )}
              </div>
              {canInstallVersion &&
              installable &&
              !isBusyStatus(installable.status) &&
              installable.status !== "installed" ? (
                <Button
                  type="button"
                  size="sm"
                  disabled={installMutation.isPending}
                  onClick={() => setTarget({ row, version: installable })}
                >
                  Install
                </Button>
              ) : null}
            </div>
          )
        })}
      </div>

      <InstallVersionDialog
        open={target !== null}
        onOpenChange={(open) => {
          if (!open) setTarget(null)
        }}
        title={`Install ${target?.row.database_name ?? "database"} v${target?.version.version ?? ""}`}
        vars={target?.version.install_vars ?? []}
        pending={installMutation.isPending}
        onInstall={(values) => {
          if (!target) return
          installMutation.mutate({
            path: {
              database_id: target.row.database_id,
              version_id: target.version.id,
            },
            body: { vars: values },
          })
        }}
      />
    </div>
  )
}

function InstallToolButton({ tool }: { tool: ToolPublic }) {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const [awaitingUninstallConfirmation, setAwaitingUninstallConfirmation] =
    useState(false)
  const installInProgress =
    tool.status === "install_queued" || tool.status === "installing"
  const uninstallInProgress = tool.status === "uninstalling"
  const updateInProgress =
    tool.status === "updating" || tool.status === "update_queued"
  const statusInProgress =
    installInProgress || uninstallInProgress || updateInProgress
  const isInstalled = tool.status === "installed"
  const isUninstallAction =
    isInstalled || uninstallInProgress || awaitingUninstallConfirmation

  useEffect(() => {
    if (!awaitingUninstallConfirmation) {
      return
    }

    if (tool.status === "uninstalled") {
      setAwaitingUninstallConfirmation(false)
      return
    }

    if (tool.status === "failed") {
      setAwaitingUninstallConfirmation(false)
      showToast("Error", "Uninstall failed", "error")
    }
  }, [awaitingUninstallConfirmation, tool.status, showToast])

  useEffect(() => {
    if (!awaitingUninstallConfirmation && !statusInProgress) {
      return
    }

    const queryKey = readToolByNameQueryKey({
      path: { tool_name: tool.name },
    })
    const dataQueryKey = readToolDatabasesQueryKey({
      path: { tool_id: tool.id },
    })
    void queryClient.invalidateQueries({ queryKey })
    const interval = setInterval(() => {
      void queryClient.invalidateQueries({ queryKey })
      void queryClient.invalidateQueries({ queryKey: dataQueryKey })
    }, 5000)

    return () => clearInterval(interval)
  }, [
    awaitingUninstallConfirmation,
    statusInProgress,
    tool.name,
    tool.id,
    queryClient,
  ])

  const refreshStatus = () => {
    void queryClient.invalidateQueries({
      queryKey: readToolByNameQueryKey({ path: { tool_name: tool.name } }),
    })
    // Installing a tool also installs the databases it requires, so the run
    // form's data state has to refresh with the tool's own status.
    return queryClient.invalidateQueries({
      queryKey: readToolDatabasesQueryKey({ path: { tool_id: tool.id } }),
    })
  }

  const installMutation = useMutation({
    ...installToolMutation(),
    onError: ({ message }) =>
      showToast("Error", message || "Could not install tool", "error"),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Installation started", "success")
      return refreshStatus()
    },
  })

  const uninstallMutation = useMutation({
    ...uninstallToolMutation(),
    onError: ({ message }) => {
      setAwaitingUninstallConfirmation(false)
      showToast("Error", message || "Could not uninstall tool", "error")
    },
    onSuccess: ({ message }) => {
      showToast("Success", message || "Uninstall started", "success")
      return refreshStatus()
    },
  })

  const mutationInProgress =
    installMutation.isPending || uninstallMutation.isPending
  const inProgress =
    statusInProgress || mutationInProgress || awaitingUninstallConfirmation

  // Which action the dialog asks about, and whether it is open. The action
  // outlives the close, so the dialog does not flip to the other one while it
  // fades out.
  const [confirmAction, setConfirmAction] = useState<"install" | "uninstall">(
    "install",
  )
  const [confirmOpen, setConfirmOpen] = useState(false)
  const uninstalling = confirmAction === "uninstall"

  const handleClick = () => {
    if (inProgress) return
    setConfirmAction(isUninstallAction ? "uninstall" : "install")
    setConfirmOpen(true)
  }

  const runConfirmedAction = () => {
    if (confirmAction === "uninstall") {
      setAwaitingUninstallConfirmation(true)
      uninstallMutation.mutate({ path: { tool_id: tool.id } })
    } else {
      installMutation.mutate({ path: { tool_id: tool.id } })
    }
    setConfirmOpen(false)
  }

  return (
    <>
      <Button disabled={inProgress} onClick={handleClick}>
        {inProgress && <LoaderCircle className="animate-spin" />}
        {awaitingUninstallConfirmation ||
        uninstallInProgress ||
        uninstallMutation.isPending
          ? "Uninstalling..."
          : installInProgress || installMutation.isPending
            ? "Installing..."
            : updateInProgress
              ? "Updating..."
              : isUninstallAction
                ? "Uninstall"
                : "Install"}
      </Button>
      <ConfirmationDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title={`${uninstalling ? "Uninstall" : "Install"} ${tool.name}?`}
        description={
          uninstalling
            ? "This removes the tool's environment from the worker. The tool cannot run until it is installed again."
            : "This prepares the tool's environment on the worker, which can take a while. Runs started meanwhile wait in the queue."
        }
        confirmLabel={uninstalling ? "Uninstall" : "Install"}
        confirmVariant={uninstalling ? "destructive" : "default"}
        pending={mutationInProgress}
        onConfirm={runConfirmedAction}
      />
    </>
  )
}

function UpdateToolButton({ tool }: { tool: ToolPublic }) {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const updateInProgress =
    tool.status === "updating" || tool.status === "update_queued"
  const busy =
    updateInProgress ||
    tool.status === "installing" ||
    tool.status === "install_queued" ||
    tool.status === "uninstalling"

  const [confirmOpen, setConfirmOpen] = useState(false)
  const updateMutation = useMutation({
    ...updateToolPostInstallMutation(),
    onError: ({ message }) =>
      showToast("Error", message || "Could not update tool", "error"),
    onSuccess: ({ message }) => {
      showToast("Success", message || "Update started", "success")
      return queryClient.invalidateQueries({
        queryKey: readToolByNameQueryKey({ path: { tool_name: tool.name } }),
      })
    },
  })

  // Updating re-runs the post-install command, so it only means something for
  // a tool that has one and an environment to run it in.
  if (
    !updateInProgress &&
    (tool.status !== "installed" || !tool.post_install)
  ) {
    return null
  }

  return (
    <>
      <Button
        variant="outline"
        disabled={busy || updateMutation.isPending}
        onClick={() => setConfirmOpen(true)}
      >
        {(updateInProgress || updateMutation.isPending) && (
          <LoaderCircle className="animate-spin" />
        )}
        {updateInProgress || updateMutation.isPending
          ? "Updating..."
          : "Update"}
      </Button>
      <ConfirmationDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title={`Update ${tool.name}?`}
        description="This re-runs the tool's post-install command against its existing environment."
        confirmLabel="Update"
        confirmVariant="default"
        pending={updateMutation.isPending}
        onConfirm={() => {
          updateMutation.mutate({ path: { tool_id: tool.id } })
          setConfirmOpen(false)
        }}
      />
    </>
  )
}

function AdminStatValue({
  label,
  value,
}: {
  label: string
  value: string | number
}) {
  return (
    <div>
      <p className="text-sm font-medium text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold">
        {typeof value === "number" ? value.toLocaleString() : value}
      </p>
    </div>
  )
}

function ToolAdminStats({ tool }: { tool: ToolPublic }) {
  const { data, isLoading } = useQuery({
    ...getToolDetailStatsOptions({ path: { tool_id: tool.id } }),
    refetchInterval: 30_000,
  })

  return (
    <div className="mb-5 rounded border p-4">
      <h3 className="mb-3 text-sm font-semibold">Usage Statistics</h3>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <AdminStatValue
          label="Runs"
          value={isLoading ? "..." : (data?.runs.total ?? 0)}
        />
        <AdminStatValue
          label="Success Rate"
          value={
            isLoading
              ? "..."
              : `${(data?.runs.success_rate_percent ?? 0).toFixed(1)}%`
          }
        />
        <AdminStatValue
          label="Avg Runtime"
          value={
            isLoading
              ? "..."
              : `${(data?.runs.average_runtime_minutes ?? 0).toFixed(1)} min`
          }
        />
        <AdminStatValue
          label="Running"
          value={isLoading ? "..." : (data?.runs.currently_running ?? 0)}
        />
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
        <div>
          <p className="text-sm font-medium">Top Users</p>
          <div className="mt-2 space-y-2">
            {data?.top_users.slice(0, 5).map((user) => (
              <div
                key={user.id}
                className="flex items-center justify-between gap-3 text-sm"
              >
                <span>{user.full_name || user.email}</span>
                <UiBadge variant="secondary">{user.count} runs</UiBadge>
              </div>
            ))}
            {!isLoading && !data?.top_users.length && (
              <p className="text-sm text-muted-foreground">No users yet.</p>
            )}
          </div>
        </div>
        <div>
          <p className="text-sm font-medium">Recent Runs</p>
          <div className="mt-2 space-y-2">
            {data?.recent_runs.slice(0, 5).map((run) => (
              <div
                key={run.id}
                className="flex items-center justify-between gap-3 text-sm"
              >
                <span>{run.name || run.owner_email}</span>
                <UiBadge variant="outline">{run.status}</UiBadge>
              </div>
            ))}
            {!isLoading && !data?.recent_runs.length && (
              <p className="text-sm text-muted-foreground">No runs yet.</p>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

function VersionSelect({
  toolName,
  current,
  versions,
}: {
  toolName: string
  current: string
  versions: ToolPublic[]
}) {
  const navigate = useNavigate()

  // A single version needs no choice.
  if (versions.length < 2) {
    return (
      <UiBadge className="ml-1 bg-primary text-primary-foreground">
        v{current}
      </UiBadge>
    )
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label="Select the tool version"
          className="ml-1 inline-flex shrink-0 items-center gap-1 rounded-md bg-primary px-2 py-0.5 text-xs font-semibold text-primary-foreground"
        >
          v{current}
          <ChevronDown className="size-3" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        {versions.map((version) => (
          <DropdownMenuItem
            key={version.id}
            onSelect={() => {
              if (version.is_default) {
                // The default answers on the plain name path, so clearing the
                // preference keeps that link working.
                forgetVersion(toolName)
                navigate({ to: "/tools/$name", params: { name: toolName } })
                return
              }
              rememberVersion(toolName, version.version ?? "")
              navigate({
                to: "/tools/$name",
                params: { name: toolName },
                search: { version: version.version ?? "" },
              })
            }}
          >
            <span
              className={version.version === current ? "font-bold" : undefined}
            >
              v{version.version}
            </span>
            {version.is_default ? " (default)" : ""}
            {!version.enabled ? " (disabled)" : ""}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function Tool() {
  const navigate = useNavigate()
  const { version } = Route.useSearch()
  const queryClient = useQueryClient()
  const currentUser = queryClient.getQueryData<UserPublic>(readUserMeQueryKey())
  const { user: permissionUser } = useAuth()
  const canEditTool = hasPermission(permissionUser, "tools:update")
  const canCreateToolVersion = hasPermission(permissionUser, "tools:create")
  const canViewToolStats = hasPermission(permissionUser, "stats:read")
  const canAdminTool = canEditTool || canCreateToolVersion || canViewToolStats
  const { name } = Route.useParams()
  const { rerun: rerunRunId } = Route.useSearch()
  const {
    isError,
    data: tool,
    isPending,
  } = useQuery({
    ...readToolByNameOptions({
      path: { tool_name: name },
      query: version ? { version } : {},
    }),
  })
  // Every version of this name, for the version dropdown.
  const { data: versions } = useQuery({
    ...readToolVersionsOptions({ path: { tool_name: name } }),
  })
  // Remember the version in use, and open the plain link on the remembered one.
  useEffect(() => {
    if (!versions) return
    if (version) {
      rememberVersion(name, version)
      return
    }
    const remembered = getLastVersion(name)
    if (!remembered) return
    if (!versions.some((candidate) => candidate.version === remembered)) {
      // The version is gone, or hidden from this user.
      forgetVersion(name)
      return
    }
    navigate({
      to: "/tools/$name",
      params: { name },
      search: {
        version: remembered,
        ...(rerunRunId ? { rerun: rerunRunId } : {}),
      },
      replace: true,
    })
  }, [name, version, versions, rerunRunId, navigate])
  // Reuse the saved parameters from the source run.
  const { data: rerunRun } = useQuery({
    ...readRunOptions({ path: { id: rerunRunId ?? "" } }),
    enabled: !!rerunRunId && !!tool,
  })
  const { data: toolData } = useQuery({
    ...readToolDatabasesOptions({ path: { tool_id: tool?.id ?? "" } }),
    enabled: !!tool && !!currentUser,
    // Follow a database install through to the run form's enabled state.
    refetchInterval: (query) => {
      const rows = query.state.data
      return rows?.some((row) =>
        row.versions.some((version) => isBusyStatus(version.status)),
      )
        ? 3000
        : false
    },
  })
  // A required attachment is ready when a run would resolve a version for it.
  const missingRequiredData = (toolData ?? []).some(
    (row) => row.required && !row.resolved_version_id,
  )
  const [favourited, setFavourited] = useState(false)
  useEffect(() => {
    if (tool) setFavourited(tool.favourited ?? false)
  }, [tool])

  if (isError)
    return (
      <div className="w-full max-w-2xl px-4 pt-12 pb-8">
        <h1 className="text-3xl font-bold">Tool Not Found</h1>
        <p>
          The requested tool could not be found. Please check the ID and try
          again.
        </p>
      </div>
    )
  if (isPending)
    return (
      <div className="flex justify-center">
        <div className="w-full max-w-5xl px-4 pt-6 pb-8">
          <h1 className="mb-2 border-b pb-2 text-4xl font-bold">{name}</h1>
          <Skeleton className="mb-4 h-5" />
          <h2 className="mb-4 text-2xl font-semibold">Configure Tool</h2>
          <Skeleton className="h-[200px]" />
        </div>
      </div>
    )
  const anonymous = !currentUser
  const defaultVersion = versions?.find(
    (candidate) => candidate.is_default && candidate.enabled !== false,
  )?.version
  // A non-default version answers on a `?version=` link only, so the page says
  // so and offers the way back to what the portal serves by default.
  const otherVersion =
    tool.version && defaultVersion && defaultVersion !== tool.version
      ? defaultVersion
      : null
  return (
    <div className="flex justify-center">
      <div className="w-full max-w-5xl px-4 pt-6 pb-8">
        {otherVersion && (
          <div className="mb-4 flex flex-wrap items-center gap-3 rounded-md border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm">
            <p className="min-w-0 flex-1">
              You are viewing v{tool.version}, which is not the default version
              of {tool.name}. The portal serves v{otherVersion} by default.
            </p>
            <Button variant="outline" size="sm" asChild>
              <RouterLink
                to="/tools/$name"
                params={{ name: tool.name }}
                onClick={() => forgetVersion(tool.name)}
              >
                View v{otherVersion}
              </RouterLink>
            </Button>
          </div>
        )}
        <div className="mb-2 flex items-center justify-between border-b pb-2">
          <div className="flex min-w-0 items-center">
            <div className="mr-2 size-10 shrink-0 overflow-hidden rounded-md border-2 md:size-12">
              <img
                src={
                  tool.image ||
                  "https://images.unsplash.com/photo-1543145499-8193615267de?auto=format&fit=crop&w=800&q=60"
                }
                alt={tool.name}
                className="h-full w-full object-cover"
              />
            </div>
            <h1 className="truncate text-4xl font-bold">{tool.name}</h1>
            {tool.version && (
              <VersionSelect
                toolName={tool.name}
                current={tool.version}
                versions={versions ?? []}
              />
            )}
          </div>
          {currentUser && (
            <div className="flex shrink-0 items-center gap-2">
              {canEditTool && (
                <Button variant="outline" asChild>
                  <RouterLink
                    to="/tools/$name/edit"
                    params={{ name: tool.name }}
                    search={{ version: tool.version ?? "" }}
                  >
                    <Pencil />
                    Edit
                  </RouterLink>
                </Button>
              )}
              <RunLocallyButton tool={tool} />
              <FavouriteButton
                tool={tool}
                isFavourited={favourited}
                setIsFavourited={setFavourited}
              />
            </div>
          )}
        </div>

        <div className="mb-2 flex flex-wrap items-center gap-1.5">
          {tool.url && (
            <Badge url={tool.url} value={tool.url} label="Home" color="blue" />
          )}
          {tool.docs_url && (
            <Badge
              url={tool.docs_url}
              value={tool.docs_url}
              label="Docs"
              color="purple"
            />
          )}
          {tool.paper_doi && (
            <Badge
              url={`https://doi.org/${tool.paper_doi}`}
              value={tool.paper_doi}
              label="DOI"
              color="red"
            />
          )}
          {tool.license && (
            <Badge value={tool.license} label="License" color="blue" />
          )}
          {tool.github_repo && (
            <>
              <GitHubBadge type="last-commit" githubRepo={tool.github_repo} />
              <GitHubBadge type="stars" githubRepo={tool.github_repo} />
            </>
          )}
          {tool.badges?.map(
            (badge) =>
              badge.badge && (
                <a
                  key={badge.badge}
                  href={badge.url || undefined}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex h-5 items-center"
                >
                  <img src={badge.badge} alt="" className="block h-5" />
                </a>
              ),
          )}
          {tool.tags?.map((tag) => (
            <RouterLink
              to="/search/$query"
              params={{ query: tag }}
              key={tag}
              aria-label={`Search for tools tagged ${tag}`}
              className="inline-flex h-5 items-center"
            >
              <UiBadge
                variant="secondary"
                className="h-5 rounded-md hover:bg-accent"
              >
                #{tag}
              </UiBadge>
            </RouterLink>
          ))}
        </div>
        <p className="mb-4">{tool.description}</p>
        <h2 className="mb-4 text-2xl font-semibold">Configure Tool</h2>
        {anonymous && (
          <p className="mb-4 text-red-600">
            You must be{" "}
            <RouterLink
              to="/login"
              className="text-blue-500 underline"
              search={{ redirect: `/tools/${tool.name}` }}
            >
              logged in
            </RouterLink>{" "}
            to run this tool
          </p>
        )}
        <RunToolForm
          key={rerunRunId}
          toolId={tool.id}
          params={tool.params || []}
          status={tool.status}
          isDisabled={
            anonymous || tool.status === "uninstalled" || missingRequiredData
          }
          minCpus={tool.min_cpus}
          maxCpus={tool.max_cpus}
          defaultCpus={tool.default_cpus}
          initialValues={
            rerunRun
              ? { ...rerunRun.params, ...(rerunRun.param_files ?? {}) }
              : undefined
          }
          initialRunName={rerunRun?.name}
          initialTags={rerunRun?.tags ?? undefined}
          initialThreads={rerunRun?.cpus ?? undefined}
          onSuccess={(run) =>
            navigate({
              to: "/runs/$runid",
              params: { runid: run.id },
              state: { runOrigin: { kind: "tool" } },
              resetScroll: true,
            })
          }
        />
        {canAdminTool && (
          <Accordion type="single" collapsible className="mt-8">
            <AccordionItem value="admin">
              <AccordionTrigger>Admin</AccordionTrigger>
              <AccordionContent>
                <div className="mb-4 flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    {canEditTool && <InstallToolButton tool={tool} />}
                    {canEditTool && <UpdateToolButton tool={tool} />}
                    {canCreateToolVersion && (
                      <CreateVersionButton tool={tool} />
                    )}
                    {canEditTool && <ToolVersionsAdmin tool={tool} />}
                  </div>
                  {canEditTool && (
                    <div className="flex gap-4">
                      <ToolToggle tool={tool} kind="summary" />
                      <ToolToggle tool={tool} kind="tool" />
                    </div>
                  )}
                </div>
                {canEditTool && (
                  <ToolDatabasesInstallControls
                    tool={tool}
                    rows={toolData ?? []}
                    canInstallVersion={hasPermission(
                      permissionUser,
                      "databases:update",
                    )}
                  />
                )}
                {canViewToolStats && <ToolAdminStats tool={tool} />}
                {currentUser?.is_superuser && (
                  <>
                    <h3 className="text-sm font-semibold">
                      Installation Log ({tool.status})
                    </h3>
                    <CodeBlock
                      code={tool.installation_log || "\n"}
                      language="bash"
                      lineNumbers
                    />
                  </>
                )}
              </AccordionContent>
            </AccordionItem>
          </Accordion>
        )}
      </div>
    </div>
  )
}

export default Tool
