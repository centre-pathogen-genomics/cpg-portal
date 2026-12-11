import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link, redirect } from "@tanstack/react-router"
import { ArrowLeft, ArrowRight } from "lucide-react"

import {
  getUserDetailStatsOptions,
  readUserByIdOptions,
} from "@/client/@tanstack/react-query.gen"
import {
  formatBytes,
  formatDateTime,
  StatsPanel,
  StatValue,
} from "@/components/Admin/shared"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import useAuth from "@/hooks/useAuth"
import { canAccessSection } from "@/lib/admin"
import { hasPermission } from "@/lib/permissions"

export const Route = createFileRoute("/_layout/admin/users/$userId")({
  component: UserDetailPage,
  beforeLoad: ({ context }) => {
    if (!canAccessSection(context.adminUser, "users")) {
      throw redirect({ to: "/admin" })
    }
  },
  head: () => ({ meta: [{ title: "User | Admin | CPG Portal" }] }),
})

function UserDetailPage() {
  const { userId } = Route.useParams()
  const { user } = useAuth()
  const canViewStats = hasPermission(user, "stats:read")
  const canViewRuns = hasPermission(user, "runs:read_all")

  const userQuery = useQuery(readUserByIdOptions({ path: { user_id: userId } }))
  const statsQuery = useQuery({
    ...getUserDetailStatsOptions({ path: { user_id: userId } }),
    enabled: canViewStats,
  })

  const account = userQuery.data
  const stats = statsQuery.data
  const displayName =
    account?.full_name || account?.email || userId.split("-")[0]

  return (
    <div className="mt-6 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link
            to="/admin/users"
            className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
          >
            <ArrowLeft className="size-4" />
            All users
          </Link>
          <h2 className="mt-1 text-2xl font-bold">{displayName}</h2>
          <p className="text-sm text-muted-foreground">{account?.email}</p>
        </div>
        {canViewRuns && (
          <Button variant="outline" asChild>
            <Link to="/admin/runs" search={{ owner: userId }}>
              All runs by this user
              <ArrowRight />
            </Link>
          </Button>
        )}
      </div>

      {userQuery.isError && (
        <p className="text-sm text-destructive">Could not load this user.</p>
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <Card className="rounded border-border py-0">
          <CardHeader className="p-5 pb-2">
            <CardTitle className="text-lg">Account</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 p-5 pt-2 text-sm">
            <div className="flex flex-wrap gap-2">
              <Badge variant={account?.is_superuser ? "default" : "secondary"}>
                {account?.is_superuser ? "Superuser" : "User"}
              </Badge>
              <Badge variant="outline">
                {account?.is_active ? "Active" : "Inactive"}
              </Badge>
              <Badge variant="outline">
                {account?.email_verified ? "Email confirmed" : "Unconfirmed"}
              </Badge>
            </div>
            <dl className="grid grid-cols-2 gap-3">
              <div>
                <dt className="text-muted-foreground">Max concurrent runs</dt>
                <dd className="font-medium">{account?.max_runs ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Max CPUs</dt>
                <dd className="font-medium">{account?.max_cpus ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Storage limit</dt>
                <dd className="font-medium">
                  {formatBytes(account?.max_storage ?? 0)}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Storage files limit</dt>
                <dd className="font-medium">
                  {account?.max_storage_files ?? "—"}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Created</dt>
                <dd className="font-medium">
                  {account ? formatDateTime(account.created_at) : "—"}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>

        {canViewStats ? (
          <StatsPanel title="Usage">
            <div className="space-y-5">
              <div className="grid grid-cols-2 gap-4">
                <StatValue label="Runs" value={stats?.runs.total ?? 0} />
                <StatValue
                  label="Success rate"
                  value={`${(stats?.runs.success_rate_percent ?? 0).toFixed(1)}%`}
                />
                <StatValue label="Files" value={stats?.files.total ?? 0} />
                <StatValue
                  label="Storage"
                  value={formatBytes(stats?.files.total_size_bytes ?? 0)}
                />
                <StatValue
                  label="Average runtime"
                  value={`${(stats?.runs.average_runtime_minutes ?? 0).toFixed(1)} min`}
                />
                <StatValue
                  label="Running"
                  value={stats?.runs.currently_running ?? 0}
                />
              </div>
              <div>
                <h3 className="text-sm font-semibold">Top tools</h3>
                <div className="mt-2 space-y-1 text-sm">
                  {(stats?.top_tools ?? []).map((tool) => (
                    <p key={tool.name} className="flex justify-between gap-3">
                      <span className="truncate">{tool.name}</span>
                      <Badge variant="secondary">{tool.count}</Badge>
                    </p>
                  ))}
                  {(stats?.top_tools ?? []).length === 0 && (
                    <p className="text-muted-foreground">No tool usage.</p>
                  )}
                </div>
              </div>
            </div>
          </StatsPanel>
        ) : (
          <StatsPanel title="Usage">
            <p className="text-sm text-muted-foreground">
              Usage statistics need the stats:read permission.
            </p>
          </StatsPanel>
        )}
      </div>

      {canViewStats && stats && stats.recent_runs.length > 0 && (
        <StatsPanel title="Recent Runs">
          <div className="space-y-0">
            {stats.recent_runs.map((run) => (
              <div
                key={run.id}
                className="flex items-start justify-between gap-3 border-b py-2 text-sm last:border-b-0"
              >
                <div className="min-w-0">
                  <p className="truncate font-medium">
                    {run.name || run.tool_name}
                  </p>
                  <p className="truncate text-muted-foreground">
                    {run.tool_name} · {formatDateTime(run.created_at)}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Badge variant="secondary">{run.status}</Badge>
                  {canViewRuns && (
                    <Button variant="ghost" size="sm" asChild>
                      <Link to="/admin/runs" search={{ run: run.id }}>
                        Facts
                      </Link>
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </StatsPanel>
      )}
    </div>
  )
}
