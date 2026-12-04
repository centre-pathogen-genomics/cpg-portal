import { useQuery } from "@tanstack/react-query"
import { LoaderCircle } from "lucide-react"

import type { ToolDetailStats, UserDetailStats } from "@/client"
import {
  getToolDetailStatsOptions,
  getUserDetailStatsOptions,
} from "@/client/@tanstack/react-query.gen"
import {
  buildStatsQuery,
  type DrilldownSelection,
  formatBytes,
  StatValue,
} from "@/components/Admin/shared"
import { Badge } from "@/components/ui/badge"

function DetailRunList({
  runs,
}: {
  runs: UserDetailStats["recent_runs"] | ToolDetailStats["recent_runs"]
}) {
  return (
    <div className="space-y-2">
      {runs.map((run) => (
        <div
          key={run.id}
          className="flex items-start justify-between gap-3 border-b py-2 text-sm last:border-b-0"
        >
          <div>
            <p className="font-medium">{run.name || run.tool_name}</p>
            <p className="text-muted-foreground">
              {run.tool_name} · {run.owner_email}
            </p>
          </div>
          <Badge variant="secondary" className="rounded">
            {run.status}
          </Badge>
        </div>
      ))}
      {runs.length === 0 && (
        <p className="text-sm text-muted-foreground">No runs in this range.</p>
      )}
    </div>
  )
}

export default function DetailPanel({
  selection,
  startDate,
  endDate,
}: {
  selection: DrilldownSelection | null
  startDate: string
  endDate: string
}) {
  const statsQuery = buildStatsQuery(startDate, endDate)
  const userDetail = useQuery({
    ...getUserDetailStatsOptions({
      path: { user_id: selection?.id ?? "" },
      query: statsQuery,
    }),
    enabled: selection?.type === "user",
  })
  const toolDetail = useQuery({
    ...getToolDetailStatsOptions({
      path: { tool_id: selection?.id ?? "" },
      query: statsQuery,
    }),
    enabled: selection?.type === "tool",
  })

  const isLoading = userDetail.isLoading || toolDetail.isLoading
  const userData = userDetail.data
  const toolData = toolDetail.data

  if (!selection) return null
  if (isLoading) {
    return (
      <div className="flex items-center gap-2 p-4 text-sm text-muted-foreground">
        <LoaderCircle className="size-4 animate-spin" />
        Loading stats
      </div>
    )
  }

  if (userData) {
    return (
      <div className="space-y-6 px-4 pb-6">
        <div className="grid grid-cols-2 gap-4">
          <StatValue label="Runs" value={userData.runs.total} />
          <StatValue
            label="Success"
            value={`${userData.runs.success_rate_percent.toFixed(1)}%`}
          />
          <StatValue label="Files" value={userData.files.total} />
          <StatValue
            label="Storage"
            value={formatBytes(userData.files.total_size_bytes)}
          />
        </div>
        <div>
          <h3 className="text-sm font-semibold">Top Tools</h3>
          <div className="mt-3 space-y-2">
            {userData.top_tools.map((tool) => (
              <div
                key={tool.name}
                className="flex justify-between gap-3 text-sm"
              >
                <span>{tool.name}</span>
                <Badge variant="secondary" className="rounded">
                  {tool.count}
                </Badge>
              </div>
            ))}
            {userData.top_tools.length === 0 && (
              <p className="text-sm text-muted-foreground">No tool usage.</p>
            )}
          </div>
        </div>
        <div>
          <h3 className="text-sm font-semibold">Recent Runs</h3>
          <div className="mt-3">
            <DetailRunList runs={userData.recent_runs} />
          </div>
        </div>
      </div>
    )
  }

  if (toolData) {
    return (
      <div className="space-y-6 px-4 pb-6">
        <div className="grid grid-cols-2 gap-4">
          <StatValue label="Runs" value={toolData.runs.total} />
          <StatValue
            label="Success"
            value={`${toolData.runs.success_rate_percent.toFixed(1)}%`}
          />
          <StatValue
            label="Average Runtime"
            value={`${toolData.runs.average_runtime_minutes.toFixed(1)} min`}
          />
          <StatValue label="Running" value={toolData.runs.currently_running} />
        </div>
        <div>
          <h3 className="text-sm font-semibold">Top Users</h3>
          <div className="mt-3 space-y-2">
            {toolData.top_users.map((user) => (
              <div key={user.id} className="flex justify-between gap-3 text-sm">
                <span>{user.full_name || user.email}</span>
                <Badge variant="secondary" className="rounded">
                  {user.count}
                </Badge>
              </div>
            ))}
            {toolData.top_users.length === 0 && (
              <p className="text-sm text-muted-foreground">No users.</p>
            )}
          </div>
        </div>
        <div>
          <h3 className="text-sm font-semibold">Recent Runs</h3>
          <div className="mt-3">
            <DetailRunList runs={toolData.recent_runs} />
          </div>
        </div>
      </div>
    )
  }

  return (
    <p className="px-4 text-sm text-destructive">Failed to load details.</p>
  )
}
