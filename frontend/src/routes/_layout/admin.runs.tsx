import { createFileRoute, redirect } from "@tanstack/react-router"

import type { RunStatus } from "@/client"
import RunLedger from "@/components/Admin/RunLedger"
import { canAccessSection } from "@/lib/admin"

const RUN_STATUSES: RunStatus[] = [
  "pending",
  "running",
  "completed",
  "failed",
  "cancelled",
]

export const RUN_GROUP_BYS = ["owner", "tool", "status", "day"] as const
export type RunGroupBy = (typeof RUN_GROUP_BYS)[number]

export interface RunLedgerSearch {
  start?: string
  end?: string
  owner?: string
  tool?: string
  status?: RunStatus
  q?: string
  groupBy?: RunGroupBy
  page?: number
  run?: string
}

export const Route = createFileRoute("/_layout/admin/runs")({
  component: RunLedger,
  beforeLoad: ({ context }) => {
    if (!canAccessSection(context.adminUser, "runs")) {
      throw redirect({ to: "/admin" })
    }
  },
  validateSearch: (search: Record<string, unknown>): RunLedgerSearch => {
    const page = Number(search.page)
    return {
      start: typeof search.start === "string" ? search.start : undefined,
      end: typeof search.end === "string" ? search.end : undefined,
      owner: typeof search.owner === "string" ? search.owner : undefined,
      tool: typeof search.tool === "string" ? search.tool : undefined,
      status: RUN_STATUSES.includes(search.status as RunStatus)
        ? (search.status as RunStatus)
        : undefined,
      q: typeof search.q === "string" && search.q ? search.q : undefined,
      groupBy: RUN_GROUP_BYS.includes(search.groupBy as RunGroupBy)
        ? (search.groupBy as RunGroupBy)
        : undefined,
      page: Number.isInteger(page) && page > 0 ? page : undefined,
      run: typeof search.run === "string" ? search.run : undefined,
    }
  },
  head: () => ({ meta: [{ title: "Runs | Admin | CPG Portal" }] }),
})
