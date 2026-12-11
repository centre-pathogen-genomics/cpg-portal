import type { LucideIcon } from "lucide-react"

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { parseTimestamp } from "@/utils"

export function MetricCard({
  title,
  value,
  subtitle,
  icon: Icon,
  iconClassName,
}: {
  title: string
  value: string | number
  subtitle: string
  icon: LucideIcon
  iconClassName: string
}) {
  return (
    <Card className="gap-0 rounded border-border py-0 shadow-sm">
      <CardContent className="flex items-start justify-between p-5">
        <div>
          <p className="text-sm font-medium text-muted-foreground">{title}</p>
          <p className="mt-1 text-2xl font-bold">
            {typeof value === "number" ? value.toLocaleString() : value}
          </p>
          <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>
        </div>
        <Icon className={`size-8 ${iconClassName}`} strokeWidth={2} />
      </CardContent>
    </Card>
  )
}

export function ProgressRow({
  label,
  count,
  total,
  colorClassName,
}: {
  label: string
  count: number
  total: number
  colorClassName: string
}) {
  const percentage = total > 0 ? (count / total) * 100 : 0
  return (
    <div className="space-y-1">
      <div className="flex justify-between gap-4 text-sm">
        <span>{label}</span>
        <span className="font-semibold">
          {count.toLocaleString()} ({percentage.toFixed(1)}%)
        </span>
      </div>
      <div className="h-2 overflow-hidden bg-muted">
        <div
          className={`h-full ${colorClassName}`}
          style={{ width: `${percentage}%` }}
        />
      </div>
    </div>
  )
}

export function StatValue({
  label,
  value,
  help,
}: {
  label: string
  value: string | number
  help?: string
}) {
  return (
    <div>
      <p className="text-sm font-medium">{label}</p>
      <p className="mt-1 text-2xl font-semibold">
        {typeof value === "number" ? value.toLocaleString() : value}
      </p>
      {help && <p className="mt-1 text-sm text-muted-foreground">{help}</p>}
    </div>
  )
}

export function StatsPanel({
  title,
  children,
}: {
  title: string
  children: React.ReactNode
}) {
  return (
    <Card className="gap-0 rounded border-border py-0 shadow-sm">
      <CardHeader className="p-5 pb-4">
        <CardTitle className="text-lg">{title}</CardTitle>
      </CardHeader>
      <CardContent className="p-5 pt-0">{children}</CardContent>
    </Card>
  )
}

export function AdminSectionHeader({
  title,
  description,
  actions,
}: {
  title: string
  description?: string
  actions?: React.ReactNode
}) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 className="text-2xl font-bold">{title}</h2>
        {description && (
          <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
            {description}
          </p>
        )}
      </div>
      {actions}
    </div>
  )
}

export function formatBytes(bytes: number) {
  if (!bytes) return "0 Bytes"
  const units = ["Bytes", "KB", "MB", "GB", "TB"]
  const unit = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  )
  return `${(bytes / 1024 ** unit).toFixed(2)} ${units[unit]}`
}

export type QuickDateFilter = "today" | "7d" | "30d" | "90d" | "all" | "custom"

export const quickDateFilters: Array<{
  label: string
  value: QuickDateFilter
}> = [
  { label: "Today", value: "today" },
  { label: "7 days", value: "7d" },
  { label: "30 days", value: "30d" },
  { label: "90 days", value: "90d" },
  { label: "All", value: "all" },
]

export function buildStatsQuery(startDate: string, endDate: string) {
  const query: { start?: string; end?: string } = {}
  // `datetime-local` inputs carry the browser's wall clock; the API compares
  // against naive-UTC columns, so send the same instant without an offset.
  if (startDate) query.start = new Date(startDate).toISOString().slice(0, 19)
  if (endDate) query.end = new Date(endDate).toISOString().slice(0, 19)
  return Object.keys(query).length ? query : undefined
}

export function formatDateTimeLocal(date: Date) {
  const pad = (value: number) => value.toString().padStart(2, "0")
  return `${[
    date.getFullYear(),
    pad(date.getMonth() + 1),
    pad(date.getDate()),
  ].join("-")}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function formatDateTime(value?: string | null) {
  if (!value) return "N/A"
  return parseTimestamp(value).toLocaleString()
}
