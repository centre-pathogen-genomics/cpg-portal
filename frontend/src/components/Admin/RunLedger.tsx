import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router"
import { RotateCcw, Search } from "lucide-react"
import { useEffect, useState } from "react"

import type {
  AdminBreakdownItem,
  AdminRunFacts,
  AdminRunRow,
  AdminRunsSummary,
  RunStatus,
  ToolMinimalPublic,
  UserPublic,
} from "@/client"
import {
  readAdminRunBreakdownOptions,
  readAdminRunFactsOptions,
  readAdminRunsOptions,
  readToolsOptions,
  readUsersOptions,
} from "@/client/@tanstack/react-query.gen"
import {
  AdminSectionHeader,
  buildStatsQuery,
  formatBytes,
  formatDateTime,
  formatDateTimeLocal,
  type QuickDateFilter,
  quickDateFilters,
  StatsPanel,
  StatValue,
} from "@/components/Admin/shared"
import { PaginatedTableFooter } from "@/components/Common/PaginatedTableFooter"
import StatusBadge from "@/components/Runs/StatusBadge"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import useAuth from "@/hooks/useAuth"
import { hasPermission } from "@/lib/permissions"
import type { RunLedgerSearch } from "@/routes/_layout/admin.runs"

const route = getRouteApi("/_layout/admin/runs")

const STATUS_OPTIONS: RunStatus[] = [
  "pending",
  "running",
  "completed",
  "failed",
  "cancelled",
]

const GROUP_OPTIONS: Array<{
  value: RunLedgerSearch["groupBy"]
  label: string
}> = [
  { value: "owner", label: "By user" },
  { value: "tool", label: "By tool" },
  { value: "status", label: "By status" },
  { value: "day", label: "By day" },
]

function formatDuration(seconds: number | null | undefined) {
  if (seconds === null || seconds === undefined) return "—"
  if (seconds < 60) return `${seconds.toFixed(0)}s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ${Math.round(seconds % 60)}s`
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

function SummaryStrip({
  summary,
  isLoading,
}: {
  summary: AdminRunsSummary | undefined
  isLoading: boolean
}) {
  return (
    <Card
      className={`rounded border-border ${isLoading ? "animate-pulse" : ""}`}
    >
      <CardContent className="grid grid-cols-2 gap-4 p-5 md:grid-cols-3 xl:grid-cols-6">
        <StatValue label="Runs" value={summary?.total ?? 0} />
        <StatValue
          label="Success"
          value={`${(summary?.success_rate_percent ?? 0).toFixed(1)}%`}
        />
        <StatValue
          label="Duration p50"
          value={formatDuration(summary?.p50_duration_seconds)}
        />
        <StatValue
          label="Duration p95"
          value={formatDuration(summary?.p95_duration_seconds)}
        />
        <StatValue
          label="CPU hours"
          value={((summary?.cpu_seconds ?? 0) / 3600).toFixed(1)}
        />
        <StatValue
          label="Input"
          value={formatBytes(summary?.input_bytes ?? 0)}
        />
      </CardContent>
    </Card>
  )
}

function Breakdown({
  groupBy,
  items,
  onSelect,
}: {
  groupBy: RunLedgerSearch["groupBy"]
  items: AdminBreakdownItem[]
  onSelect: (item: AdminBreakdownItem) => void
}) {
  return (
    <div className="space-y-2">
      {items.map((item) => (
        <button
          key={item.key}
          type="button"
          onClick={() => onSelect(item)}
          className="flex w-full items-center justify-between gap-3 rounded-md border px-3 py-2 text-left text-sm transition-colors hover:border-primary"
        >
          <span className="min-w-0 truncate font-medium">{item.label}</span>
          <span className="flex shrink-0 items-center gap-3 text-muted-foreground">
            {groupBy !== "status" && item.failed > 0 && (
              <Badge className="rounded bg-red-100 text-red-800 hover:bg-red-100">
                {item.failed} failed
              </Badge>
            )}
            <span>{item.count.toLocaleString()}</span>
          </span>
        </button>
      ))}
      {items.length === 0 && (
        <p className="text-sm text-muted-foreground">No runs match.</p>
      )}
    </div>
  )
}

function FactsSheet({
  facts,
  isLoading,
  isError,
  onClose,
}: {
  facts: AdminRunFacts | undefined
  isLoading: boolean
  isError: boolean
  onClose: () => void
}) {
  return (
    <Sheet open onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        <SheetHeader>
          <SheetTitle>
            {facts ? facts.name || facts.id.split("-")[0] : "Run facts"}
          </SheetTitle>
          <SheetDescription>
            Timings and sizes only; parameters, logs and outputs stay with the
            owner.
          </SheetDescription>
        </SheetHeader>
        {isLoading || (!facts && !isError) ? (
          <p className="px-4 text-sm text-muted-foreground">Loading…</p>
        ) : isError || !facts ? (
          <p className="px-4 text-sm text-destructive">
            Could not load this run.
          </p>
        ) : (
          <div className="space-y-6 px-4 pb-6">
            <div className="grid grid-cols-2 gap-4">
              <StatValue
                label="Tool"
                value={`${facts.tool_name} ${facts.tool_version}`}
              />
              <StatValue label="Owner" value={facts.owner_email} />
              <StatValue label="Status" value={facts.status} />
              <StatValue label="CPUs" value={facts.cpus ?? 1} />
              <StatValue
                label="Duration"
                value={formatDuration(facts.duration_seconds)}
              />
              <StatValue
                label="Input"
                value={`${facts.n_input_files} · ${formatBytes(facts.input_bytes ?? 0)}`}
              />
            </div>
            <div>
              <h3 className="text-sm font-semibold">Parameter names</h3>
              <div className="mt-2 flex flex-wrap gap-2">
                {facts.param_keys.map((key) => (
                  <Badge key={key} variant="secondary">
                    {key}
                  </Badge>
                ))}
                {facts.param_keys.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    No parameters.
                  </p>
                )}
              </div>
            </div>
            {facts.database_selections.length > 0 && (
              <div>
                <h3 className="text-sm font-semibold">Databases</h3>
                <div className="mt-2 space-y-1 text-sm">
                  {facts.database_selections.map((database) => (
                    <p key={String(database.version_id)}>
                      {String(database.name)} · v{String(database.version)}
                    </p>
                  ))}
                </div>
              </div>
            )}
            {facts.input_files.length > 0 && (
              <div>
                <h3 className="text-sm font-semibold">Input files</h3>
                <div className="mt-2 space-y-1 text-sm">
                  {facts.input_files.map((file) => (
                    <p key={file.id} className="flex justify-between gap-3">
                      <span className="truncate text-muted-foreground">
                        {file.file_type ?? "file"} · {file.id.split("-")[0]}
                      </span>
                      <span>{formatBytes(file.size ?? 0)}</span>
                    </p>
                  ))}
                </div>
              </div>
            )}
            {facts.tags.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {facts.tags.map((tag) => (
                  <Badge key={tag} variant="outline">
                    {tag}
                  </Badge>
                ))}
              </div>
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}

export default function RunLedger() {
  const search = route.useSearch()
  const navigate = useNavigate({ from: "/admin/runs" })
  const { user } = useAuth()
  const canListUsers = hasPermission(user, "users:list")

  const page = search.page ?? 1
  const [pageSize, setPageSize] = useState(25)
  const [nameDraft, setNameDraft] = useState(search.q ?? "")

  useEffect(() => {
    setNameDraft(search.q ?? "")
  }, [search.q])

  const setSearch = (patch: Partial<RunLedgerSearch>) => {
    void navigate({
      to: "/admin/runs",
      search: { ...search, ...patch },
    })
  }
  const update = (patch: Partial<RunLedgerSearch>) => {
    setSearch({ ...patch, page: patch.page ?? 1 })
  }

  const range = buildStatsQuery(search.start ?? "", search.end ?? "")
  const filters = {
    ...(range ?? {}),
    ...(search.owner ? { owner_id: search.owner } : {}),
    ...(search.tool ? { tool_name: search.tool } : {}),
    ...(search.status ? { statuses: [search.status] } : {}),
    ...(search.q ? { name: search.q } : {}),
  }
  const groupBy = search.groupBy ?? "owner"

  const runsQuery = useQuery({
    ...readAdminRunsOptions({
      query: {
        ...filters,
        order_by: "-created_at",
        skip: (page - 1) * pageSize,
        limit: pageSize,
      },
    }),
    placeholderData: keepPreviousData,
    refetchInterval: 15_000,
  })
  const breakdownQuery = useQuery({
    ...readAdminRunBreakdownOptions({
      query: { ...filters, group_by: groupBy, limit: 25 },
    }),
    placeholderData: keepPreviousData,
  })
  const factsQuery = useQuery({
    ...readAdminRunFactsOptions({ path: { run_id: search.run ?? "" } }),
    enabled: Boolean(search.run),
  })
  const usersQuery = useQuery({
    ...readUsersOptions({ query: { skip: 0, limit: 10000 } }),
    enabled: canListUsers,
  })
  const toolsQuery = useQuery(
    readToolsOptions({ query: { skip: 0, limit: 1000 } }),
  )

  const users = usersQuery.data?.data ?? []
  const toolNames = Array.from(
    new Set(
      (toolsQuery.data?.data ?? []).map((tool: ToolMinimalPublic) => tool.name),
    ),
  ).sort()
  const rows = runsQuery.data?.data ?? []
  const total = runsQuery.data?.count ?? 0

  const applyQuickDateFilter = (filter: QuickDateFilter) => {
    if (filter === "all") {
      update({ start: undefined, end: undefined })
      return
    }
    const end = new Date()
    const start = new Date(end)
    if (filter === "today") {
      start.setHours(0, 0, 0, 0)
    } else {
      start.setDate(start.getDate() - Number.parseInt(filter, 10))
    }
    update({
      start: formatDateTimeLocal(start),
      end: formatDateTimeLocal(end),
    })
  }

  const selectBreakdown = (item: AdminBreakdownItem) => {
    if (groupBy === "owner") update({ owner: item.key })
    else if (groupBy === "tool") update({ tool: item.key })
    else if (groupBy === "status") update({ status: item.key as RunStatus })
    else {
      update({
        start: formatDateTimeLocal(new Date(`${item.key}T00:00:00Z`)),
        end: formatDateTimeLocal(new Date(`${item.key}T23:59:59Z`)),
      })
    }
  }

  const resetFilters = () => void navigate({ to: "/admin/runs", search: {} })

  return (
    <div className="mt-6">
      <AdminSectionHeader
        title="Runs"
        description="Every user's runs, read-only. Facts show timings and input sizes; parameters, logs and outputs stay with the owner."
      />
      <div className="space-y-5">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-2">
            <Label>Range</Label>
            <div className="flex flex-wrap gap-2">
              {quickDateFilters.map((filter) => (
                <Button
                  key={filter.value}
                  type="button"
                  variant="outline"
                  onClick={() => applyQuickDateFilter(filter.value)}
                >
                  {filter.label}
                </Button>
              ))}
            </div>
          </div>
          <div className="space-y-2">
            <Label htmlFor="runs-start">Start</Label>
            <Input
              id="runs-start"
              type="datetime-local"
              value={search.start ?? ""}
              onChange={(event) =>
                update({ start: event.target.value || undefined })
              }
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="runs-end">End</Label>
            <Input
              id="runs-end"
              type="datetime-local"
              value={search.end ?? ""}
              onChange={(event) =>
                update({ end: event.target.value || undefined })
              }
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="runs-status">Status</Label>
            <select
              id="runs-status"
              className="h-9 rounded-md border bg-background px-3"
              value={search.status ?? ""}
              onChange={(event) =>
                update({
                  status: (event.target.value || undefined) as
                    | RunStatus
                    | undefined,
                })
              }
            >
              <option value="">All statuses</option>
              {STATUS_OPTIONS.map((status) => (
                <option key={status} value={status}>
                  {status}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-2">
            <Label htmlFor="runs-tool">Tool</Label>
            <select
              id="runs-tool"
              className="h-9 max-w-[220px] rounded-md border bg-background px-3"
              value={search.tool ?? ""}
              onChange={(event) =>
                update({ tool: event.target.value || undefined })
              }
            >
              <option value="">All tools</option>
              {toolNames.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </div>
          {canListUsers && (
            <div className="space-y-2">
              <Label htmlFor="runs-owner">User</Label>
              <select
                id="runs-owner"
                className="h-9 max-w-[220px] rounded-md border bg-background px-3"
                value={search.owner ?? ""}
                onChange={(event) =>
                  update({ owner: event.target.value || undefined })
                }
              >
                <option value="">All users</option>
                {users.map((owner: UserPublic) => (
                  <option key={owner.id} value={owner.id}>
                    {owner.full_name || owner.email}
                  </option>
                ))}
              </select>
            </div>
          )}
          <form
            className="flex items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              update({ q: nameDraft.trim() || undefined })
            }}
          >
            <div className="space-y-2">
              <Label htmlFor="runs-name">Run name</Label>
              <Input
                id="runs-name"
                value={nameDraft}
                onChange={(event) => setNameDraft(event.target.value)}
                placeholder="Search"
              />
            </div>
            <Button
              type="submit"
              variant="outline"
              size="icon"
              aria-label="Search runs"
            >
              <Search />
            </Button>
          </form>
          <Button type="button" variant="ghost" onClick={resetFilters}>
            <RotateCcw />
            Reset
          </Button>
        </div>

        <SummaryStrip
          summary={runsQuery.data?.summary}
          isLoading={runsQuery.isLoading}
        />

        <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_320px]">
          <div className="min-w-0">
            <Card className="overflow-hidden rounded border-border py-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Run</TableHead>
                    <TableHead>Tool</TableHead>
                    <TableHead>Owner</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Created</TableHead>
                    <TableHead>Duration</TableHead>
                    <TableHead>CPUs</TableHead>
                    <TableHead>Inputs</TableHead>
                    <TableHead>
                      <span className="sr-only">Facts</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((run: AdminRunRow) => (
                    <TableRow key={run.id}>
                      <TableCell className="max-w-[180px] truncate font-medium">
                        {run.name || run.id.split("-")[0]}
                      </TableCell>
                      <TableCell className="max-w-[140px] truncate">
                        {run.tool_name}
                        {run.tool_version ? ` v${run.tool_version}` : ""}
                      </TableCell>
                      <TableCell className="max-w-[180px] truncate">
                        {canListUsers ? (
                          <Link
                            to="/admin/users/$userId"
                            params={{ userId: run.owner_id }}
                            className="hover:underline"
                          >
                            {run.owner_name || run.owner_email}
                          </Link>
                        ) : (
                          run.owner_email
                        )}
                      </TableCell>
                      <TableCell>
                        <StatusBadge status={run.status} />
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-muted-foreground">
                        {formatDateTime(run.created_at)}
                      </TableCell>
                      <TableCell>
                        {formatDuration(run.duration_seconds)}
                      </TableCell>
                      <TableCell>{run.cpus ?? 1}</TableCell>
                      <TableCell className="whitespace-nowrap">
                        {(run.n_input_files ?? 0) > 0
                          ? `${run.n_input_files} · ${formatBytes(run.input_bytes ?? 0)}`
                          : "—"}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setSearch({ run: run.id })}
                        >
                          Facts
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {!runsQuery.isLoading && rows.length === 0 && (
                <p className="p-6 text-sm text-muted-foreground">
                  No runs match these filters.
                </p>
              )}
              {runsQuery.isError && (
                <p className="p-6 text-sm text-destructive">
                  Could not load runs.
                </p>
              )}
            </Card>
            <PaginatedTableFooter
              isLoading={runsQuery.isLoading}
              isFetching={runsQuery.isFetching}
              itemLabel="runs"
              onPageChange={(next) => update({ page: next })}
              onPageSizeChange={(next) => {
                setPageSize(next)
                update({ page: 1 })
              }}
              page={page}
              pageSize={pageSize}
              totalCount={total}
            />
          </div>

          <div className="min-w-0">
            <StatsPanel title="Breakdown">
              <div className="space-y-3">
                <div className="flex flex-wrap gap-1">
                  {GROUP_OPTIONS.map((option) => (
                    <Button
                      key={option.value}
                      type="button"
                      size="sm"
                      variant={groupBy === option.value ? "default" : "outline"}
                      onClick={() => update({ groupBy: option.value })}
                    >
                      {option.label}
                    </Button>
                  ))}
                </div>
                <Breakdown
                  groupBy={groupBy}
                  items={breakdownQuery.data?.items ?? []}
                  onSelect={selectBreakdown}
                />
              </div>
            </StatsPanel>
          </div>
        </div>
      </div>

      {search.run && (
        <FactsSheet
          facts={factsQuery.data}
          isLoading={factsQuery.isLoading}
          isError={factsQuery.isError}
          onClose={() => setSearch({ run: undefined })}
        />
      )}
    </div>
  )
}
