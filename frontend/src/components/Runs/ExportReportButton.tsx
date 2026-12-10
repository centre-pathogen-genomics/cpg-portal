import { Download, LoaderCircle } from "lucide-react"
import { lazy, Suspense, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { humanReadableFileSize } from "@/lib/format"
import {
  nextFrame,
  serializeRunReport,
  waitForReportReady,
} from "@/lib/report/serializeRunReport"
import type { RunPublic, RunStatus } from "../../client"
import useCustomToast from "../../hooks/useCustomToast"

// The report composition (and the sequence parser it uses) is only needed
// while an export is in flight, so keep it out of the run page's chunk.
const RunReportDocument = lazy(() => import("./RunReportDocument"))

interface ExportReportButtonProps {
  run: RunPublic
  logs: string
  status: RunStatus
  llmSummary: string | null
}

const reportFileName = (run: RunPublic) => {
  const name =
    (run.name || "run").replace(/[^A-Za-z0-9._ -]+/g, "_").trim() || "run"
  return `${name}-${run.id.slice(0, 8)}.html`
}

/**
 * Save the run as one standalone HTML file: the same renderers, with every
 * asset inlined, links back to this portal, and the chart, tree and sequence
 * viewers kept live by their own bundles. The report is mounted off screen
 * only while exporting, then serialised.
 */
const ExportReportButton = ({
  run,
  logs,
  status,
  llmSummary,
}: ExportReportButtonProps) => {
  const [exporting, setExporting] = useState(false)
  const [rendering, setRendering] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)
  const showToast = useCustomToast()

  const exportReport = async () => {
    setExporting(true)
    setRendering(true)
    try {
      // The off-screen report commits after this handler returns.
      await nextFrame()
      await nextFrame()
      const container = containerRef.current
      if (!container) throw new Error("The report did not render")

      await waitForReportReady(container)
      const origin = window.location.origin
      const fileName = reportFileName(run)
      const html = await serializeRunReport(container, {
        origin,
        title: `${run.name || `Run ${run.id}`} - CPG Portal report`,
      })

      const blob = new Blob([html], { type: "text/html;charset=utf-8" })
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = fileName
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 10_000)

      showToast(
        "Report exported",
        `Saved ${fileName} (${humanReadableFileSize(blob.size)}).`,
        "success",
      )
    } catch (error) {
      console.error("Report export failed:", error)
      showToast(
        "Could not export the report",
        error instanceof Error ? error.message : String(error),
        "error",
      )
    } finally {
      setRendering(false)
      setExporting(false)
    }
  }

  return (
    <>
      <Button
        size="sm"
        variant="outline"
        disabled={exporting}
        onClick={() => void exportReport()}
        aria-label="Export run report as HTML"
      >
        {exporting ? <LoaderCircle className="animate-spin" /> : <Download />}
        {exporting ? "Preparing..." : "Export report"}
      </Button>
      {rendering && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed top-0 -left-[10000px] w-[900px]"
        >
          <div ref={containerRef}>
            <Suspense fallback={null}>
              <RunReportDocument
                run={run}
                logs={logs}
                status={status}
                llmSummary={llmSummary}
                origin={window.location.origin}
              />
            </Suspense>
          </div>
        </div>
      )}
    </>
  )
}

export default ExportReportButton
