import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Bot, LoaderCircle, Pause, Play, Save } from "lucide-react"
import { useEffect, useState } from "react"

import {
  pauseQueueMutation,
  readAppSettingsOptions,
  readAppSettingsQueryKey,
  readQueueStatusOptions,
  readQueueStatusQueryKey,
  resumeQueueMutation,
  updateAppSettingsMutation,
} from "@/client/@tanstack/react-query.gen"
import CreateTool from "@/components/Admin/CreateTool"
import DatabasesSection from "@/components/Admin/DatabasesSection"
import {
  formatDateTime,
  StatsPanel,
  StatValue,
} from "@/components/Admin/shared"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { hasPermission } from "@/lib/permissions"

function QueueControls() {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const canUpdate = hasPermission(user, "admin:update")
  const [reason, setReason] = useState("")
  const { data, isLoading } = useQuery({
    ...readQueueStatusOptions(),
    refetchInterval: 15_000,
  })

  const pauseMutation = useMutation({
    ...pauseQueueMutation(),
    onSuccess: () => {
      setReason("")
      queryClient.invalidateQueries({ queryKey: readQueueStatusQueryKey() })
      showToast("Success", "Queue drain started.", "success")
    },
    onError: () => {
      showToast("Error", "Failed to drain the queue.", "error")
    },
  })
  const resumeMutation = useMutation({
    ...resumeQueueMutation(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: readQueueStatusQueryKey() })
      showToast("Success", "Queue resumed.", "success")
    },
    onError: () => {
      showToast("Error", "Failed to resume the queue.", "error")
    },
  })

  const isBusy = pauseMutation.isPending || resumeMutation.isPending
  const statusLabel = data?.queue_paused
    ? data.running_runs > 0
      ? "Draining"
      : "Paused"
    : "Accepting"

  return (
    <StatsPanel title="Queue Controls">
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-sm font-medium">Queue state</p>
            <div className="mt-2 flex items-center gap-2">
              <Badge
                className={
                  data?.queue_paused
                    ? "rounded bg-amber-100 text-amber-800 hover:bg-amber-100"
                    : "rounded bg-emerald-100 text-emerald-800 hover:bg-emerald-100"
                }
              >
                {isLoading ? "Loading" : statusLabel}
              </Badge>
              {data?.queue_paused_at && (
                <span className="text-sm text-muted-foreground">
                  since {formatDateTime(data.queue_paused_at)}
                </span>
              )}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-4 text-right">
            <StatValue label="Pending" value={data?.pending_runs ?? 0} />
            <StatValue label="Running" value={data?.running_runs ?? 0} />
          </div>
        </div>
        {data?.queue_pause_reason && (
          <p className="text-sm text-muted-foreground">
            {data.queue_pause_reason}
          </p>
        )}
        {canUpdate ? (
          <div className="flex flex-col gap-3 sm:flex-row">
            <Input
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="Drain reason"
              disabled={data?.queue_paused || isBusy}
            />
            {data?.queue_paused ? (
              <Button
                type="button"
                onClick={() => resumeMutation.mutate({})}
                disabled={isBusy}
              >
                {resumeMutation.isPending ? (
                  <LoaderCircle className="animate-spin" />
                ) : (
                  <Play />
                )}
                Resume
              </Button>
            ) : (
              <Button
                type="button"
                variant="outline"
                onClick={() =>
                  pauseMutation.mutate({
                    body: { reason: reason.trim() || null },
                  })
                }
                disabled={isBusy}
              >
                {pauseMutation.isPending ? (
                  <LoaderCircle className="animate-spin" />
                ) : (
                  <Pause />
                )}
                Drain
              </Button>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">
            Pausing and resuming needs the admin:update permission.
          </p>
        )}
      </div>
    </StatsPanel>
  )
}

function LlmSettingsPanel() {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const canUpdate = hasPermission(user, "settings:update")
  const [model, setModel] = useState("")
  const { data, isLoading, isError } = useQuery(readAppSettingsOptions())
  const savedModel = data?.llm_model ?? ""

  useEffect(() => {
    setModel(savedModel)
  }, [savedModel])

  const mutation = useMutation({
    ...updateAppSettingsMutation(),
    onSuccess: (updatedSettings) => {
      setModel(updatedSettings.llm_model ?? "")
      queryClient.invalidateQueries({ queryKey: readAppSettingsQueryKey() })
      showToast("Success", "LLM model updated.", "success")
    },
    onError: () => {
      showToast("Error", "Failed to update the LLM model.", "error")
    },
  })

  const trimmedModel = model.trim()
  const canSave =
    canUpdate &&
    trimmedModel.length > 0 &&
    trimmedModel !== savedModel &&
    !mutation.isPending

  return (
    <StatsPanel title="LLM Settings">
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          if (!canSave) return
          mutation.mutate({ body: { llm_model: trimmedModel } })
        }}
      >
        <div className="flex items-start gap-3">
          <Bot className="mt-1 size-6 text-indigo-500" />
          <div>
            <p className="text-sm font-medium">Summary model</p>
            <p className="mt-1 text-sm text-muted-foreground">
              Used when generating AI summaries for completed runs.
            </p>
          </div>
        </div>
        <div className="space-y-2">
          <Label htmlFor="llm-model">Model name</Label>
          <Input
            id="llm-model"
            value={model}
            onChange={(event) => setModel(event.target.value)}
            disabled={!canUpdate || isLoading || mutation.isPending}
            placeholder="gemini-2.5-flash"
          />
          {isError && (
            <p className="text-sm text-destructive">
              Failed to load LLM settings.
            </p>
          )}
        </div>
        <Button type="submit" disabled={!canSave}>
          <Save />
          Save Model
        </Button>
        {!canUpdate && (
          <p className="text-sm text-muted-foreground">
            Editing the summary model needs the settings:update permission.
          </p>
        )}
      </form>
    </StatsPanel>
  )
}

export default function OperationsPanel() {
  const { user } = useAuth()
  const canCreateTool = hasPermission(user, "tools:create")
  const canReadSettings = hasPermission(user, "settings:read")
  const canReadQueue = hasPermission(user, "admin:read")
  const canReadDatabases = hasPermission(user, "databases:read")
  const hasControls = canCreateTool || canReadSettings || canReadQueue

  return (
    <>
      {hasControls && (
        <section className="mt-6">
          <div className="mb-5">
            <h2 className="text-2xl font-bold">Controls</h2>
          </div>
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
            {canCreateTool && (
              <StatsPanel title="Create Tool">
                <CreateTool variant="panel" />
              </StatsPanel>
            )}
            {canReadSettings && <LlmSettingsPanel />}
            {canReadQueue && <QueueControls />}
          </div>
        </section>
      )}

      {canReadDatabases && (
        <section id="databases" className="mt-8">
          <div className="mb-5">
            <h2 className="text-2xl font-bold">Databases</h2>
            <p className="text-sm text-muted-foreground">
              Create, install and update reference databases shared by tools.
            </p>
          </div>
          <DatabasesSection />
        </section>
      )}
    </>
  )
}
