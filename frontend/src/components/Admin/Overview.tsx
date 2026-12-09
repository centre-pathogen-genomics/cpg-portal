import { useQuery } from "@tanstack/react-query"
import { Activity, Database, Users, Wrench } from "lucide-react"
import { useState } from "react"

import type { SystemStats, ToolMinimalPublic } from "@/client"
import {
  getSystemStatsOptions,
  readToolsOptions,
} from "@/client/@tanstack/react-query.gen"
import DetailPanel from "@/components/Admin/DetailPanel"
import {
  buildStatsQuery,
  type DrilldownSelection,
  formatBytes,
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
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"

export default function Overview() {
  const [startDate, setStartDate] = useState("")
  const [endDate, setEndDate] = useState("")
  const [quickDateFilter, setQuickDateFilter] = useState<QuickDateFilter>("all")
  const [selection, setSelection] = useState<DrilldownSelection | null>(null)
  const statsQuery = buildStatsQuery(startDate, endDate)
  const {
    data: stats,
    isLoading,
    error,
  } = useQuery({
    ...getSystemStatsOptions(statsQuery ? { query: statsQuery } : undefined),
    refetchInterval: 30_000,
  })
  const { data: tools } = useQuery(
    readToolsOptions({ query: { skip: 0, limit: 1000 } }),
  )

  if (error) {
    return (
      <div className="border border-destructive bg-destructive/10 p-4 text-destructive">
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
  const toolsByName = new Map(
    (tools?.data ?? []).map((tool: ToolMinimalPublic) => [tool.name, tool]),
  )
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

  return (
    <>
      <div className="mb-6 flex flex-wrap items-end justify-end gap-3">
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

      <div
        className={`grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-4 ${
          isLoading ? "animate-pulse" : ""
        }`}
      >
        <MetricCard
          title="Total Users"
          value={data?.users.total ?? 0}
          subtitle={`${data?.users.active ?? 0} active`}
          icon={Users}
          iconClassName="text-blue-500"
        />
        <MetricCard
          title="Total Files"
          value={data?.files.total ?? 0}
          subtitle={formatBytes(data?.files.total_size_bytes ?? 0)}
          icon={Database}
          iconClassName="text-emerald-500"
        />
        <MetricCard
          title="Total Runs"
          value={runTotal}
          subtitle={`${data?.runs.currently_running ?? 0} running`}
          icon={Activity}
          iconClassName="text-violet-500"
        />
        <MetricCard
          title="Tools Available"
          value={data?.tools.enabled ?? 0}
          subtitle={`${data?.tools.total ?? 0} total`}
          icon={Wrench}
          iconClassName="text-orange-500"
        />
      </div>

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
            <StatValue label="Superusers" value={data?.users.superusers ?? 0} />
            <StatValue
              label="Active Last 30 Days"
              value={data?.users.active_last_30_days ?? 0}
            />
          </div>
        </StatsPanel>

        <StatsPanel title="Run Status Distribution">
          <div className="space-y-4">
            <ProgressRow
              label="Completed"
              count={runStatuses.completed ?? 0}
              total={runTotal}
              colorClassName="bg-emerald-500"
            />
            <ProgressRow
              label="Running"
              count={runStatuses.running ?? 0}
              total={runTotal}
              colorClassName="bg-blue-500"
            />
            <ProgressRow
              label="Pending"
              count={runStatuses.pending ?? 0}
              total={runTotal}
              colorClassName="bg-amber-400"
            />
            <ProgressRow
              label="Failed"
              count={runStatuses.failed ?? 0}
              total={runTotal}
              colorClassName="bg-red-500"
            />
            <ProgressRow
              label="Cancelled"
              count={runStatuses.cancelled ?? 0}
              total={runTotal}
              colorClassName="bg-slate-500"
            />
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
              <button
                type="button"
                key={tool.name}
                className="flex w-full items-center justify-between gap-4 text-left text-sm"
                onClick={() => {
                  const selectedTool = toolsByName.get(tool.name)
                  if (!selectedTool) return
                  setSelection({
                    type: "tool",
                    id: selectedTool.id,
                    label: selectedTool.name,
                  })
                }}
                disabled={!toolsByName.has(tool.name)}
              >
                <span>{tool.name}</span>
                <Badge className="rounded bg-sky-100 text-sky-800 hover:bg-sky-100">
                  {tool.count} runs
                </Badge>
              </button>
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

      <Sheet
        open={selection !== null}
        onOpenChange={(open) => {
          if (!open) setSelection(null)
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>{selection?.label}</SheetTitle>
            <SheetDescription>Tool analytics</SheetDescription>
          </SheetHeader>
          <DetailPanel
            selection={selection}
            startDate={startDate}
            endDate={endDate}
          />
        </SheetContent>
      </Sheet>
    </>
  )
}
