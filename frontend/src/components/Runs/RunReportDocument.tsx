import { Suspense, useEffect, useState } from "react"
import { Badge } from "@/components/ui/badge"
import { humanReadableFileSize } from "@/lib/format"
import type {
  FilePublic,
  FilePublicChild,
  RunPublic,
  RunStatus,
} from "../../client"
import { humanReadableDateTime, parseTimestamp } from "../../utils"
import Markdown from "../Common/Markdown"
import FileRenderer, {
  canRenderFile,
  PreviewLoading,
} from "../Render/FileRenderer"
import { type RenderableFile, useFileBlob } from "../Render/fileSource"
import { portalRenderable } from "../Render/portalFileLoader"
import InteractivePreview from "./InteractivePreview"
import ParamTag from "./ParamTag"
import ReportTabs, { type ReportTabItem } from "./ReportTabs"
import { hasProfilerReadings, RunProfilerContent } from "./RunProfiler"
import RunTimeline from "./RunTimeline"
import StatusBadge from "./StatusBadge"

type PortableFile = FilePublic | FilePublicChild

function runtimeLabel(run: RunPublic): string {
  if (!run.started_at) return "…"
  const end = run.finished_at
    ? parseTimestamp(run.finished_at)
    : run.status === "running"
      ? new Date()
      : null
  if (!end) return "…"
  const seconds = Math.max(
    0,
    Math.floor(
      (end.getTime() - parseTimestamp(run.started_at).getTime()) / 1000,
    ),
  )
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m ${
    seconds % 60
  }s`
}

/** One file's bytes, so the serialiser can turn the link into a data URL. */
function EmbeddedFileLink({ file }: { file: PortableFile }) {
  const renderable: RenderableFile = {
    key: file.id,
    name: file.name,
    file_type: file.file_type,
    size: file.size,
    is_group: file.is_group,
  }
  const blob = useFileBlob(renderable)
  // Create the URL in an effect: StrictMode's simulated remount cleans the
  // effect up and runs it again, so a memoized URL would be revoked while the
  // link still points at it.
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    const next = URL.createObjectURL(blob)
    setUrl(next)
    return () => URL.revokeObjectURL(next)
  }, [blob])

  return (
    <a
      href={url ?? undefined}
      download={file.name}
      data-report-file={file.id}
      className="text-primary underline underline-offset-2"
    >
      Save
    </a>
  )
}

const FileLoading = () => (
  <span role="status" className="text-muted-foreground">
    Preparing…
  </span>
)

function ReportFileCard({
  file,
  origin,
}: {
  file: FilePublic
  origin: string
}) {
  const children =
    file.children && file.children.length > 0 ? file.children : [file]
  // A group card lists the member files; a single file's name is its heading.
  const showChildNames = children.length > 1 || children[0]?.id !== file.id
  return (
    <div className="report-block flex flex-col gap-2 rounded-lg border p-3">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="min-w-0 break-words font-semibold">{file.name}</h3>
        <span className="shrink-0 whitespace-nowrap text-muted-foreground text-sm">
          {file.size != null
            ? humanReadableFileSize(file.size)
            : "Unknown size"}
        </span>
      </div>
      <ul className="flex flex-col gap-1 text-sm">
        {children.map((child) => (
          <li key={child.id} className="flex items-baseline gap-3">
            {showChildNames && (
              <span className="mr-auto truncate">{child.name}</span>
            )}
            <Suspense fallback={<FileLoading />}>
              <EmbeddedFileLink file={child} />
            </Suspense>
            <a
              href={`${origin}/files/${child.id}`}
              className="underline underline-offset-2 hover:text-primary"
            >
              Open in portal
            </a>
          </li>
        ))}
      </ul>
    </div>
  )
}

function ReportMetadata({ run, origin }: { run: RunPublic; origin: string }) {
  const toolVersion = run.tool_version || run.tool.version
  const params = Object.keys(run.params ?? {}).filter(
    (key) => run.params[key] !== null,
  )

  const items: Array<{ title: string; value: React.ReactNode }> = [
    { title: "Status", value: <StatusBadge status={run.status} /> },
    {
      title: "Tool",
      value: (
        <a
          href={`${origin}/tools/${encodeURIComponent(run.tool.name)}${
            toolVersion ? `?version=${encodeURIComponent(toolVersion)}` : ""
          }`}
          className="underline underline-offset-2 hover:text-primary"
        >
          {toolVersion ? `${run.tool.name} (v${toolVersion})` : run.tool.name}
        </a>
      ),
    },
    {
      title: "Parameters",
      value: (
        <div className="flex flex-wrap">
          {params.map((key) => (
            <div key={key} className="my-1 mr-1">
              <ParamTag param={key} value={run.params[key]} />
            </div>
          ))}
          {params.length === 0 && (
            <span className="text-muted-foreground">None</span>
          )}
        </div>
      ),
    },
    { title: "CPUs", value: String(run.cpus) },
    {
      title: "Started",
      value: run.started_at ? humanReadableDateTime(run.started_at) : "…",
    },
    { title: "Runtime", value: runtimeLabel(run) },
  ]

  if (run.data?.length) {
    items.push({
      title: "Databases",
      value: (
        <div className="flex flex-wrap gap-1">
          {run.data.map((selection) => (
            <Badge
              key={`${selection.name}-${selection.version_id}`}
              variant="outline"
            >
              {selection.name} v{selection.version}
            </Badge>
          ))}
        </div>
      ),
    })
  }
  if (run.shared) items.push({ title: "Shared", value: "Anyone with a link" })
  if (run.shared && run.owner_name) {
    items.push({ title: "Owner", value: run.owner_name })
  }
  if (run.tags?.length) {
    items.push({
      title: "Tags",
      value: (
        <div className="flex flex-wrap gap-1">
          {run.tags.map((tag) => (
            <Badge key={tag}>{tag}</Badge>
          ))}
        </div>
      ),
    })
  }
  if (run.notes)
    items.push({
      title: "Notes",
      value: <div className="whitespace-pre-wrap break-words">{run.notes}</div>,
    })

  return (
    <section className="report-block mb-6 flex flex-col gap-2">
      {items.map(({ title, value }) => (
        <div key={title} className="flex items-start gap-3">
          <div className="w-32 shrink-0 font-medium">{title}</div>
          <div className="min-w-0">{value}</div>
        </div>
      ))}
    </section>
  )
}

export interface RunReportDocumentProps {
  run: RunPublic
  logs: string
  status: RunStatus
  llmSummary: string | null
  /** The portal that generated the report, e.g. https://portal.example.org */
  origin: string
}

/**
 * The run page's useful content as one document: metadata, timeline, every
 * output file, every visualisation, then the logs and resource charts. Mounted
 * off screen only while an export runs; the serialiser turns its blob URLs and
 * canvases into a single standalone file.
 */
function RunReportDocument({
  run,
  logs,
  status,
  llmSummary,
  origin,
}: RunReportDocumentProps) {
  const runHref = `${origin}/runs/${run.id}`
  const previewFiles = run.files?.filter(canRenderFile) ?? []
  const showSummary = run.tool.llm_summary_enabled && !!llmSummary
  const profiler =
    hasProfilerReadings(run) ||
    run.status === "running" ||
    run.status === "pending"

  // Same tabs as the run page: the AI summary first when there is one, then a
  // tab per renderable output.
  const resultTabs: ReportTabItem[] = []
  if (showSummary) {
    resultTabs.push({
      id: "llm_summary",
      label: "AI Summary",
      content: (
        <div>
          <p className="mb-2 text-sm font-bold text-destructive">
            Large Language Models (AI) are prone to hallucinations and mistakes.
            Please use with caution.
          </p>
          <Markdown markdown={llmSummary ?? ""} />
        </div>
      ),
    })
  }
  for (const file of previewFiles) {
    resultTabs.push({
      id: file.id,
      label: file.name.toLocaleUpperCase(),
      content: (
        <div className="report-block flex flex-col gap-2">
          <Suspense fallback={<PreviewLoading />}>
            <InteractivePreview file={file}>
              <FileRenderer
                file={portalRenderable(file)}
                showUnsupportedMessage={false}
                showTooLargeMessage
              />
            </InteractivePreview>
          </Suspense>
        </div>
      ),
    })
  }
  const resultInitial = showSummary ? "llm_summary" : previewFiles[0]?.id

  return (
    <div className="report-root w-full bg-background text-foreground">
      <header className="report-block mb-6 border-b pb-4">
        <p className="mb-1 text-sm uppercase tracking-wide text-muted-foreground">
          CPG Portal run report
        </p>
        <h1 className="text-2xl font-semibold">
          {run.name || `Run ${run.id}`}
        </h1>
        <p className="mt-1 text-sm">
          <a
            href={runHref}
            className="text-primary underline underline-offset-2"
          >
            {runHref}
          </a>
        </p>
        {!run.shared && (
          // The owner can always open it; anyone this report is passed to
          // cannot until the run is shared.
          <p className="mt-1 text-muted-foreground text-sm">
            This run is not shared, so this link opens for the run's owner only.
          </p>
        )}
      </header>

      <ReportMetadata run={run} origin={origin} />

      <RunTimeline
        steps={run.tool.timeline ?? []}
        logs={logs}
        status={status}
      />

      {run.files.length > 0 && (
        <section className="mb-6">
          <h2 className="mb-3 text-lg font-semibold">Files</h2>
          <div className="report-files flex flex-nowrap gap-3 overflow-x-auto pb-2">
            {run.files.map((file) => (
              <div key={file.id} className="w-[300px] shrink-0">
                <ReportFileCard file={file} origin={origin} />
              </div>
            ))}
          </div>
        </section>
      )}

      {resultTabs.length > 0 && (
        <section className="mb-6">
          <h2 className="mb-3 text-lg font-semibold">Results</h2>
          <ReportTabs items={resultTabs} initial={resultInitial} />
        </section>
      )}

      {run.tool.explanation_of_results_markdown && (
        <section className="report-block mb-6">
          <h2 className="mb-2 text-lg font-semibold">Explanation of Results</h2>
          <Markdown markdown={run.tool.explanation_of_results_markdown} />
        </section>
      )}

      <section className="report-block mb-6">
        <h2 className="mb-2 text-lg font-semibold">Tool Logs</h2>
        <pre className="max-h-[600px] overflow-auto whitespace-pre-wrap break-all rounded-md border bg-muted p-3 text-xs">
          {logs || run.stdout || "No output"}
        </pre>
      </section>

      <section className="report-block mb-6">
        <h2 className="mb-2 text-lg font-semibold">Command</h2>
        <pre className="overflow-auto whitespace-pre-wrap break-all rounded-md border bg-muted p-3 text-xs">
          {run.command || "No command recorded"}
        </pre>
      </section>

      <section className="report-block mb-6">
        <h2 className="mb-2 text-lg font-semibold">Environment</h2>
        <pre className="max-h-[400px] overflow-auto whitespace-pre-wrap break-all rounded-md border bg-muted p-3 text-xs">
          {run.conda_env_pinned || "No environment"}
        </pre>
      </section>

      {profiler && (
        <section className="report-block mb-6">
          <h2 className="mb-3 text-lg font-semibold">Resources</h2>
          <RunProfilerContent run={run} />
        </section>
      )}

      <footer className="mt-8 border-t pt-3 text-muted-foreground text-xs">
        Generated {humanReadableDateTime(new Date().toISOString())} from{" "}
        <a href={origin} className="underline underline-offset-2">
          {origin}
        </a>
        . This report can contain confidential run output.
      </footer>
    </div>
  )
}

export default RunReportDocument
