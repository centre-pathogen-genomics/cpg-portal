import { type ReactNode, useMemo } from "react"
import { parseFile } from "seqparse"
import { useTheme } from "@/components/theme-provider"
import type { FilePublic } from "../../client"
import { type RenderableFile, useFileText } from "../Render/fileSource"

/** Parsed chart and sequence data is embedded for files up to this size, so
    large reports can still be interactive. Reports may reach ~50 MB. */
const MAX_INTERACTIVE_BYTES = 50 * 1024 * 1024

type PayloadKind = "vega" | "newick" | "seqviz" | "table"

const payloadKind = (fileType?: string | null): PayloadKind | null => {
  if (fileType === "vega" || fileType === "vega-lite") return "vega"
  if (fileType === "newick") return "newick"
  if (fileType === "fasta" || fileType === "genbank") return "seqviz"
  if (fileType === "csv" || fileType === "tsv") return "table"
  return null
}

// The same colours the sequence viewers use on the run page, fixed at export
// time because the saved report cannot read the portal's theme tokens.
const bpColors = (dark: boolean) =>
  dark
    ? { A: "#42a5f5", T: "#ef5350", C: "#66bb6a", G: "#ffa726" }
    : { A: "#1976d2", T: "#d32f2f", C: "#388e3c", G: "#f57c00" }

/**
 * The data attributes that let the report's inline runtime rebuild this file
 * as an interactive viewer. `null` leaves the rendered static preview alone.
 */
function payloadAttributes(
  kind: PayloadKind,
  file: FilePublic,
  text: string,
  dark: boolean,
): Record<string, string> | null {
  if (kind === "table") {
    // No rows here: the runtime parses the file's already-embedded download
    // data URL, so tabular content is not stored twice.
    return {
      "data-report-table": file.file_type === "tsv" ? "tsv" : "csv",
      "data-report-file": file.id,
    }
  }

  if (kind === "vega") {
    try {
      const spec = JSON.parse(text)
      return {
        "data-report-viewer": "vega",
        "data-report-spec": JSON.stringify(spec),
        // Match the run page: vega-lite needs more room for its titles.
        "data-report-margin": file.file_type === "vega-lite" ? "110" : "65",
      }
    } catch {
      return null
    }
  }

  if (kind === "newick") {
    const newick = text.trim()
    return newick
      ? { "data-report-viewer": "newick", "data-report-newick": newick }
      : null
  }

  let sequences: Array<{
    name: string
    seq: string
    annotations: unknown[]
    viewer: string
  }>
  try {
    const parsed = parseFile(text, { fileName: file.name })
    sequences = parsed.map((sequence) => {
      const length = sequence.seq?.length ?? 0
      const viewer =
        file.file_type === "fasta"
          ? length > 200_000
            ? "circular"
            : "linear"
          : (file.size ?? 0) > 2_000_000
            ? "circular"
            : "both"
      return {
        name: sequence.name ?? "",
        seq: sequence.seq ?? "",
        annotations: sequence.annotations ?? [],
        viewer,
      }
    })
  } catch {
    return null
  }
  if (sequences.length === 0) return null

  const payload = JSON.stringify({
    base: {
      bpColors: bpColors(dark),
      showComplement: false,
      // The saved report cannot reach Google Fonts.
      disableExternalFonts: true,
      style: { height: "500px", width: "100%" },
    },
    sequences,
  })
  if (payload.length > MAX_INTERACTIVE_BYTES) return null
  return { "data-report-viewer": "seqviz", "data-report-seqviz": payload }
}

function ViewerPayload({
  file,
  kind,
  children,
}: {
  file: FilePublic
  kind: PayloadKind
  children: ReactNode
}) {
  const { resolvedTheme } = useTheme()
  const renderable: RenderableFile = {
    key: file.id,
    name: file.name,
    file_type: file.file_type,
    size: file.size,
    is_group: file.is_group,
  }
  const text = useFileText(renderable)
  const attributes = useMemo(
    () => payloadAttributes(kind, file, text, resolvedTheme === "dark"),
    [kind, file, text, resolvedTheme],
  )
  if (!attributes) return <>{children}</>
  return <div {...attributes}>{children}</div>
}

/**
 * The rendered preview, with the file's viewer payload attached where the
 * saved report can rebuild it interactively. The static preview inside is the
 * fallback: without scripting, or if the payload is too large, it stays.
 */
function InteractivePreview({
  file,
  children,
}: {
  file: FilePublic
  children: ReactNode
}) {
  const kind = payloadKind(file.file_type)
  if (!kind || (file.size ?? 0) > MAX_INTERACTIVE_BYTES) return <>{children}</>
  return (
    <ViewerPayload file={file} kind={kind}>
      {children}
    </ViewerPayload>
  )
}

export default InteractivePreview
