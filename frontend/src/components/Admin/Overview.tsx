import { useQuery } from "@tanstack/react-query"
import { getRouteApi, Link } from "@tanstack/react-router"
import {
  Activity,
  ArrowRight,
  Database,
  ShieldCheck,
  Users,
  Wrench,
} from "lucide-react"
import { useState } from "react"

import type { SystemStats } from "@/client"
import {
  getSystemStatsOptions,
  readQueueStatusOptions,
  readToolsOptions,
  readUsersOptions,
} from "@/client/@tanstack/react-query.gen"
import {
  buildStatsQuery,
  formatBytes,
  formatDateTime,
  formatDateTimeLocal,
  MetricCard,
  ProgressRow,
  type QuickDateFilter,
  quickDateFilters,
  StatsPanel,
  StatValue,
} from "@/components/Admin/shared"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { visibleAdminSections } from "@/lib/admin"
import { hasPermission } from "@/lib/permissions"

const adminRoute = getRouteApi("/_layout/admin")

const SECTION_COPY: Record<string, string> = {
  runs: "Filter every user's runs by status, tool, user and date.",
  users: "Approve accounts, edit quotas and remove users.",
  signup: "Decide which addresses may register without approval.",
  operations: "Run queue, tool creation, LLM settings and shared databases.",
}

const RUN_STATUS_ROWS = [
  { status: "completed", label: "Completed", colorClassName: "bg-emerald-500" },
  { status: "running", label: "Running", colorClassName: "bg-blue-500" },
  { status: "pending", label: "Pending", colorClassName: "bg-amber-400" },
  { status: "failed", label: "Failed", colorClassName: "bg-red-500" },
  { status: "cancelled", label: "Cancelled", colorClassName: "bg-slate-500" },
] as const

function QueueSnapshot() {
  const { data, isLoading } = useQuery({
    ...readQueueStatusOptions(),
    refetchInterval: 15_000,
  })
  const paused = data?.queue_paused
  const stateLabel = isLoading
    ? "Loading"
    : paused
      ? (data?.running_runs ?? 0) > 0
        ? "Draining"
        : "Paused"
      : "Accepting"

  return (
    <StatsPanel title="Run Queue">
      <div className="space-y-4">
        <div className="flex items-center justify-between gap-3">
          <Badge
            className={
              paused
                ? "rounded bg-amber-100 text-amber-800 hover:bg-amber-100"
                : "rounded bg-emerald-100 text-emerald-800 hover:bg-emerald-100"
            }
          >
            {stateLabel}
          </Badge>
          <span className="text-sm text-muted-foreground">
            {data?.reserved_cpus ?? 0} / {data?.total_cpus ?? 0} CPUs
          </span>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <StatValue label="Pending" value={data?.pending_runs ?? 0} />
          <StatValue label="Running" value={data?.running_runs ?? 0} />
        </div>
        {paused && data?.queue_pause_reason && (
          <p className="text-sm text-muted-foreground">
            {data.queue_pause_reason}
          </p>
        )}
        <Button variant="outline" size="sm" asChild>
          <Link to="/admin/operations">
            Manage queue
            <ArrowRight />
          </Link>
        </Button>
      </div>
    </StatsPanel>
  )
}

function PendingApprovals() {
  const { data } = useQuery({
    ...readUsersOptions({ query: { skip: 0, limit: 1, pending: true } }),
    refetchInterval: 60_000,
  })

  return (
    <StatsPanel title="Accounts Awaiting Approval">
      <div className="space-y-4">
        <StatValue label="Pending" value={data?.count ?? 0} />
        <p className="text-sm text-muted-foreground">
          These accounts confirmed their email and wait for someone to let them
          in.
        </p>
        <Button variant="outline" size="sm" asChild>
          <Link to="/admin/users" search={{ status: "pending" }}>
            Review accounts
            <ArrowRight />
          </Link>
        </Button>
      </div>
    </StatsPanel>
  )
}

export default function Overview() {
  const { adminUser: user } = adminRoute.useRouteContext()
  const [startDate, setStartDate] = useState("")
  const [endDate, setEndDate] = useState("")
  const [quickDateFilter, setQuickDateFilter] = useState<QuickDateFilter>("all")

  const canViewStats = hasPermission(user, "stats:read")
  const canViewQueue = hasPermission(user, "admin:read")
  const canListUsers = hasPermission(user, "users:list")
  const canViewRuns = hasPermission(user, "runs:read_all")
  const otherSections = visibleAdminSections(user).filter(
    (section) => section.id !== "overview",
  )

  const statsQuery = buildStatsQuery(startDate, endDate)
  const {
    data: stats,
    isLoading,
    error,
  } = useQuery({
    ...getSystemStatsOptions(statsQuery ? { query: statsQuery } : undefined),
    enabled: canViewStats,
    refetchInterval: 30_000,
  })
  const { data: tools } = useQuery({
    ...readToolsOptions({ query: { skip: 0, limit: 1000 } }),
    enabled: canViewStats,
  })
  if (error) {
    return (
      <div className="mt-6 border border-destructive bg-destructive/10 p-4 text-destructive">
        Failed to load admin statistics. Please check your permissions and try
        again.
      </div>
    )
  }

  const data = stats as SystemStats | undefined
  const runTotal = data?.runs.total ?? 0
  const runStatuses = data?.runs.by_status ?? {}
  const fileTypes = Object.entries(data?.files.by_type ?? {})
    .sort(([, first], [, second]) => second - first)
    .slice(0, 5)
  const fileTypeTotal = Object.values(data?.files.by_type ?? {}).reduce(
    (sum, count) => sum + count,
    0,
  )
  const popularTools = data?.tools.most_popular ?? []
  const recentRuns = data?.recent_runs ?? []
  const visibleToolNames = new Set((tools?.data ?? []).map((tool) => tool.name))
  const rangeSearch = {
    start: startDate || undefined,
    end: endDate || undefined,
  }
  const applyQuickDateFilter = (filter: QuickDateFilter) => {
    setQuickDateFilter(filter)
    if (filter === "all" || filter === "custom") {
      setStartDate("")
      setEndDate("")
      return
    }

    const end = new Date()
    const start = new Date(end)
    if (filter === "today") {
      start.setHours(0, 0, 0, 0)
    } else {
      const days = Number.parseInt(filter, 10)
      start.setDate(start.getDate() - days)
    }

    setStartDate(formatDateTimeLocal(start))
    setEndDate(formatDateTimeLocal(end))
  }

  const hasSnapshotWidgets = canViewQueue || canListUsers

  return (
    <>
      {canViewStats && (
        <div className="mt-6 mb-6 flex flex-wrap items-end justify-end gap-3">
          <div className="space-y-2">
            <Label>Range</Label>
            <div className="flex flex-wrap gap-2">
              {quickDateFilters.map((filter) => (
                <Button
                  key={filter.value}
                  type="button"
                  variant={
                    quickDateFilter === filter.value ? "default" : "outline"
                  }
                  onClick={() => applyQuickDateFilter(filter.value)}
                >
                  {filter.label}
                </Button>
              ))}
            </div>
          </div>
          <div className="space-y-2">
            <Label htmlFor="admin-start-date">Start</Label>
            <Input
              id="admin-start-date"
              type="datetime-local"
              value={startDate}
              onChange={(event) => {
                setStartDate(event.target.value)
                setQuickDateFilter("custom")
              }}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="admin-end-date">End</Label>
            <Input
              id="admin-end-date"
              type="datetime-local"
              value={endDate}
              onChange={(event) => {
                setEndDate(event.target.value)
                setQuickDateFilter("custom")
              }}
            />
          </div>
        </div>
      )}

      {canViewStats && (
        <div
          className={`mb-6 grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-4 ${
            isLoading ? "animate-pulse" : ""
          }`}
        >
          {canListUsers ? (
            <Link to="/admin/users">
              <MetricCard
                title="Total Users"
                value={data?.users.total ?? 0}
                subtitle={`${data?.users.active ?? 0} active · ${
                  data?.users.pending ?? 0
                } awaiting approval`}
                icon={Users}
                iconClassName="text-blue-500"
              />
            </Link>
          ) : (
            <MetricCard
              title="Total Users"
              value={data?.users.total ?? 0}
              subtitle={`${data?.users.active ?? 0} active · ${
                data?.users.pending ?? 0
              } awaiting approval`}
              icon={Users}
              iconClassName="text-blue-500"
            />
          )}
          <MetricCard
            title="Total Files"
            value={data?.files.total ?? 0}
            subtitle={formatBytes(data?.files.total_size_bytes ?? 0)}
            icon={Database}
            iconClassName="text-emerald-500"
          />
          {canViewRuns ? (
            <Link to="/admin/runs" search={rangeSearch}>
              <MetricCard
                title="Total Runs"
                value={runTotal}
                subtitle={`${data?.runs.currently_running ?? 0} running`}
                icon={Activity}
                iconClassName="text-violet-500"
              />
            </Link>
          ) : (
            <MetricCard
              title="Total Runs"
              value={runTotal}
              subtitle={`${data?.runs.currently_running ?? 0} running`}
              icon={Activity}
              iconClassName="text-violet-500"
            />
          )}
          <MetricCard
            title="Tools Available"
            value={data?.tools.enabled ?? 0}
            subtitle={`${data?.tools.total ?? 0} total`}
            icon={Wrench}
            iconClassName="text-orange-500"
          />
        </div>
      )}

      {hasSnapshotWidgets && (
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          {canViewQueue && <QueueSnapshot />}
          {canListUsers && <PendingApprovals />}
        </div>
      )}

      {!canViewStats && (
        <section className="mt-6">
          <h2 className="text-2xl font-bold">Your admin tools</h2>
          <p className="mt-1 mb-5 text-sm text-muted-foreground">
            Statistics need the stats:read permission. These are the sections
            your account can use.
          </p>
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
            {otherSections.map((section) => (
              <Link
                key={section.id}
                to={section.to}
                className="rounded-lg border p-5 transition-colors hover:border-primary"
              >
                <div className="flex items-center justify-between gap-3">
                  <h3 className="text-lg font-semibold">{section.label}</h3>
                  {section.id === "users" && (
                    <Users className="text-blue-500" />
                  )}
                  {section.id === "runs" && (
                    <Activity className="text-violet-500" />
                  )}
                  {section.id === "signup" && (
                    <ShieldCheck className="text-emerald-500" />
                  )}
                  {section.id === "operations" && (
                    <Wrench className="text-orange-500" />
                  )}
                </div>
                <p className="mt-2 text-sm text-muted-foreground">
                  {SECTION_COPY[section.id]}
                </p>
              </Link>
            ))}
          </div>
        </section>
      )}

      {canViewStats && (
        <>
          <div className="mt-7 grid grid-cols-1 gap-5 lg:grid-cols-2">
            <StatsPanel title="User Statistics">
              <div className="space-y-5">
                <StatValue label="Total Users" value={data?.users.total ?? 0} />
                <StatValue
                  label="Active Users"
                  value={data?.users.active ?? 0}
                  help={`${
                    data?.users.total
                      ? (
                          ((data.users.active ?? 0) / data.users.total) *
                          100
                        ).toFixed(1)
                      : "0.0"
                  }% of total`}
                />
                <StatValue
                  label="Awaiting Approval"
                  value={data?.users.pending ?? 0}
                  help="Confirmed email, not yet activated"
                />
                <StatValue
                  label="Superusers"
                  value={data?.users.superusers ?? 0}
                />
                <StatValue
                  label="Active Last 30 Days"
                  value={data?.users.active_last_30_days ?? 0}
                />
              </div>
            </StatsPanel>

            <StatsPanel title="Run Status Distribution">
              <div className="space-y-4">
                {RUN_STATUS_ROWS.map((row) => {
                  const item = (
                    <ProgressRow
                      key={row.status}
                      label={row.label}
                      count={runStatuses[row.status] ?? 0}
                      total={runTotal}
                      colorClassName={row.colorClassName}
                    />
                  )
                  return canViewRuns ? (
                    <Link
                      key={row.status}
                      to="/admin/runs"
                      search={{ ...rangeSearch, status: row.status }}
                      className="block hover:opacity-80"
                    >
                      {item}
                    </Link>
                  ) : (
                    <div key={row.status}>{item}</div>
                  )
                })}
                <div className="flex justify-between pt-2 text-sm text-muted-foreground">
                  <span>Success Rate</span>
                  <Badge className="rounded bg-emerald-100 text-emerald-800 hover:bg-emerald-100">
                    {(data?.runs.success_rate_percent ?? 0).toFixed(1)}%
                  </Badge>
                </div>
              </div>
            </StatsPanel>

            <StatsPanel title="Storage Overview">
              <div className="space-y-5">
                <StatValue
                  label="Total Storage Used"
                  value={`${(data?.files.total_size_gb ?? 0).toFixed(2)} GB`}
                />
                <StatValue
                  label="Saved Files Storage"
                  value={`${(data?.files.saved_size_gb ?? 0).toFixed(2)} GB`}
                  help={`${data?.files.saved ?? 0} files saved permanently`}
                />
                <StatValue
                  label="Temporary Files"
                  value={data?.files.temporary ?? 0}
                  help={`${(
                    (data?.files.total_size_gb ?? 0) -
                      (data?.files.saved_size_gb ?? 0)
                  ).toFixed(2)} GB`}
                />
              </div>
            </StatsPanel>

            <StatsPanel title="Top File Types">
              <div className="space-y-4">
                {fileTypes.map(([type, count]) => (
                  <ProgressRow
                    key={type}
                    label={type.toUpperCase()}
                    count={count}
                    total={fileTypeTotal}
                    colorClassName="bg-teal-600"
                  />
                ))}
                {fileTypes.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    No files available.
                  </p>
                )}
              </div>
            </StatsPanel>

            <StatsPanel title="Most Popular Tools">
              <div className="space-y-3">
                {popularTools.slice(0, 5).map((tool) => (
                  <div
                    key={tool.name}
                    className="flex w-full items-center justify-between gap-4 text-sm"
                  >
                    {visibleToolNames.has(tool.name) ? (
                      <Link
                        to="/tools/$name"
                        params={{ name: tool.name }}
                        className="truncate hover:underline"
                      >
                        {tool.name}
                      </Link>
                    ) : (
                      <span className="truncate">{tool.name}</span>
                    )}
                    {canViewRuns ? (
                      <Link
                        to="/admin/runs"
                        search={{ ...rangeSearch, tool: tool.name }}
                      >
                        <Badge className="rounded bg-sky-100 text-sky-800 hover:bg-sky-100">
                          {tool.count} runs
                        </Badge>
                      </Link>
                    ) : (
                      <Badge className="rounded bg-sky-100 text-sky-800 hover:bg-sky-100">
                        {tool.count} runs
                      </Badge>
                    )}
                  </div>
                ))}
                {popularTools.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    No runs in this range.
                  </p>
                )}
              </div>
            </StatsPanel>

            <StatsPanel title="System Performance">
              <div className="space-y-5">
                <StatValue
                  label="Runs Last 24h"
                  value={data?.runs.last_24_hours ?? 0}
                />
                <StatValue
                  label="Average Runtime"
                  value={`${(data?.runs.average_runtime_minutes ?? 0).toFixed(1)} min`}
                />
                <StatValue
                  label="Currently Running"
                  value={data?.runs.currently_running ?? 0}
                />
                <StatValue
                  label="Average File Size"
                  value={formatBytes(data?.files.average_size_bytes ?? 0)}
                />
              </div>
            </StatsPanel>
          </div>

          <div className="mt-7">
            <StatsPanel title="Recent Runs">
              <div className="space-y-0">
                {recentRuns.map((run) => (
                  <div
                    key={run.id}
                    className="flex items-start justify-between gap-3 border-b py-2 text-sm last:border-b-0"
                  >
                    <div className="min-w-0">
                      {canViewRuns ? (
                        <Link
                          to="/admin/runs"
                          search={{ run: run.id }}
                          className="block truncate font-medium hover:underline"
                        >
                          {run.name || run.tool_name}
                        </Link>
                      ) : (
                        <p className="truncate font-medium">
                          {run.name || run.tool_name}
                        </p>
                      )}
                      <p className="truncate text-muted-foreground">
                        {run.tool_name} ·{" "}
                        {canListUsers ? (
                          <Link
                            to="/admin/users/$userId"
                            params={{ userId: run.owner_id }}
                            className="hover:underline"
                          >
                            {run.owner_email}
                          </Link>
                        ) : (
                          run.owner_email
                        )}{" "}
                        · {formatDateTime(run.created_at)}
                      </p>
                    </div>
                    <Badge variant="secondary" className="rounded">
                      {run.status}
                    </Badge>
                  </div>
                ))}
                {recentRuns.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    No runs in this range.
                  </p>
                )}
              </div>
            </StatsPanel>
          </div>
        </>
      )}
    </>
  )
}
