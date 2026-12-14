import { useQuery } from "@tanstack/react-query"
import {
  createFileRoute,
  type HistoryState,
  Link,
  linkOptions,
  useLocation,
  useNavigate,
} from "@tanstack/react-router"
import { Suspense, useState } from "react"
import { ErrorBoundary } from "react-error-boundary"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import type { RunPublic } from "../../../client"
import { readRunOptions } from "../../../client/@tanstack/react-query.gen"
import AISummaryButton from "../../../components/AI/AISummary"
import AccessError from "../../../components/Common/AccessError"
import ReactMarkdown from "../../../components/Common/Markdown"
import DownloadAllFilesButton from "../../../components/Files/DownloadAllFilesButton"
import FileRenderer, {
  canRenderFile,
  PreviewLoading,
} from "../../../components/Render/FileRenderer"
import { portalRenderable } from "../../../components/Render/portalFileLoader"
import SendNewickToTrakkaButton from "../../../components/Render/SendNewickToTrakkaButton"
import CancelRunButton from "../../../components/Runs/CancelRunButton"
import DeleteRunButton from "../../../components/Runs/DeleteRunButton"
import EditRunName from "../../../components/Runs/EditableRunName"
import ExportReportButton from "../../../components/Runs/ExportReportButton"
import OutputAccordion from "../../../components/Runs/OutputAccordion"
import OutputFile from "../../../components/Runs/OutputFile"
import ReuseRunSettingsButton from "../../../components/Runs/ReuseRunSettingsButton"
import RunMetadata from "../../../components/Runs/RunMetadata"
import RunProfiler from "../../../components/Runs/RunProfiler"
import RunTimeline from "../../../components/Runs/RunTimeline"
import ShareRunButton from "../../../components/Runs/ShareRunButton"
import useAuth from "../../../hooks/useAuth"
import useRunLogs from "../../../hooks/useRunLogs"
import useRunToolVersion from "../../../hooks/useRunToolVersion"

export const Route = createFileRoute("/_layout/runs/$runid")({
  component: Run,
})

function RunDetailSkeleton() {
  return (
    <div className="w-full max-w-5xl space-y-4 justify-self-center px-2">
      <Skeleton className="h-5 w-40" />
      <Skeleton className="h-10 w-full" />
      <Skeleton className="h-[200px] w-full" />
    </div>
  )
}

function RunDetail() {
  const { runid } = Route.useParams()
  const { data: run, isPending } = useQuery({
    ...readRunOptions({ path: { id: runid } }),
    refetchInterval: (query) =>
      ["running", "pending"].includes(query.state.data?.status || "")
        ? 3000
        : false,
    refetchIntervalInBackground: true,
    throwOnError: true,
  })

  if (isPending || !run) {
    return <RunDetailSkeleton />
  }

  return <RunDetailContent run={run} />
}

function getRunBackLink(run: RunPublic, origin: HistoryState["runOrigin"]) {
  switch (origin?.kind) {
    case "file":
      return {
        label: origin.fileName,
        options: linkOptions({
          to: "/files/$fileId",
          params: { fileId: origin.fileId },
          search: { groupId: origin.groupId },
        }),
      }
    case "tool":
      return {
        label: run.tool.name,
        options: linkOptions({
          to: "/tools/$name",
          params: { name: run.tool.name },
          search: { version: run.tool_version },
        }),
      }
    default:
      return { label: "My Runs", options: linkOptions({ to: "/runs" }) }
  }
}

function RunDetailContent({ run }: { run: RunPublic }) {
  const navigate = useNavigate({ from: Route.fullPath })
  const origin = useLocation({ select: (location) => location.state.runOrigin })
  const backLink = getRunBackLink(run, origin)
  const reuseVersion = useRunToolVersion(run)
  const { user } = useAuth()
  const [llmSummary, setLlmSummary] = useState<string | null>(
    run.llm_summary || null,
  )
  const { logs, status } = useRunLogs(run)
  // Sharing a run lets others read it, so ownership decides what is shown.
  const isOwner = run.owner_id === user?.id
  // Every output the renderer can draw gets a tab; the renderer decides what
  // it can show, so size is not a reason to leave one out.
  const fileTabs = run.files?.filter(canRenderFile) ?? []
  const firstTab =
    run.tool.llm_summary_enabled && llmSummary ? "llm_summary" : fileTabs[0]?.id

  return (
    <div className="w-full max-w-5xl justify-self-center overflow-x-hidden px-2">
      <div className="flex items-center justify-between gap-2">
        <Link
          {...backLink.options}
          className="min-w-0 truncate font-semibold hover:text-primary"
        >
          ← Back to {backLink.label}
        </Link>
        <div className="flex shrink-0 items-center gap-2">
          {isOwner && <ShareRunButton run={run} />}
          <ExportReportButton
            run={run}
            logs={logs}
            status={status}
            llmSummary={llmSummary}
          />
          {isOwner && (
            <ReuseRunSettingsButton
              onClick={() =>
                void navigate({
                  to: "/tools/$name",
                  params: { name: run.tool.name },
                  search: { rerun: run.id, version: reuseVersion },
                  resetScroll: true,
                })
              }
            />
          )}
          {isOwner &&
            (["running", "pending"].includes(run.status) ? (
              <CancelRunButton run_id={run.id} />
            ) : (
              <DeleteRunButton
                run_id={run.id}
                onDelete={() => navigate({ to: "/runs" })}
              />
            ))}
        </div>
      </div>
      <div className="mt-1 mb-2 flex items-start border-b">
        <EditRunName run={run} editable={isOwner} />
      </div>
      <div className="my-4">
        <RunMetadata run={run} editable={isOwner} />
      </div>
      <RunTimeline
        steps={run.tool.timeline ?? []}
        logs={logs}
        status={status}
      />
      {run.files.length > 0 && (
        <>
          <div className="mb-4 flex items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Files</h2>
            <DownloadAllFilesButton
              files={run.files}
              zipFileName={run.name ?? run.id.split("-")[0]}
            />
          </div>
          <div className="mb-4 flex flex-nowrap overflow-x-auto">
            {run.files.map((file) => (
              <div key={file.id} className="mr-2 mb-2">
                <OutputFile
                  file={file}
                  runId={run.id}
                  runName={run.name}
                  copyFile={!isOwner}
                />
              </div>
            ))}
          </div>
          {fileTabs.length > 0 && (
            <>
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-lg font-semibold">Results</h2>
                {run.tool.llm_summary_enabled && !llmSummary && isOwner && (
                  <AISummaryButton runId={run.id} onGenerated={setLlmSummary} />
                )}
              </div>
              <Tabs defaultValue={firstTab} className="overflow-y-auto">
                <TabsList
                  variant="line"
                  className="w-full justify-start overflow-x-auto pb-2 [scrollbar-width:thin]"
                >
                  {run.tool.llm_summary_enabled && llmSummary && (
                    <TabsTrigger value="llm_summary">AI Summary</TabsTrigger>
                  )}
                  {fileTabs.map((file) => (
                    <TabsTrigger value={file.id} key={file.id}>
                      {file.name.toLocaleUpperCase()}
                    </TabsTrigger>
                  ))}
                </TabsList>
                {run.tool.llm_summary_enabled && llmSummary && (
                  <TabsContent value="llm_summary" className="p-4">
                    <p className="mb-2 text-sm font-bold text-destructive">
                      Large Language Models (AI) are prone to hallucinations and
                      mistakes. Please use with caution.
                    </p>
                    <ReactMarkdown markdown={llmSummary} />
                  </TabsContent>
                )}
                {fileTabs.map((file) => (
                  <TabsContent value={file.id} key={file.id} className="p-4">
                    <Suspense fallback={<PreviewLoading />}>
                      <FileRenderer
                        file={portalRenderable(file)}
                        showUnsupportedMessage={false}
                        showTooLargeMessage
                        newickActions={(newick) => (
                          <SendNewickToTrakkaButton newick={newick} />
                        )}
                      />
                    </Suspense>
                  </TabsContent>
                ))}
              </Tabs>
            </>
          )}
        </>
      )}
      <OutputAccordion
        run={run}
        logs={logs}
        status={status}
        resources={<RunProfiler run={run} />}
      />
    </div>
  )
}

function Run() {
  return (
    <div className="w-full">
      <ErrorBoundary
        fallbackRender={({ error }) => (
          <AccessError error={error} backTo="/runs" backLabel="My Runs" />
        )}
      >
        <RunDetail />
      </ErrorBoundary>
    </div>
  )
}

export default Run
