import { useEffect, useMemo, useRef, useState } from "react"
import { VegaEmbed, type VegaEmbedProps } from "react-vega"
import type { EmbedOptions, VisualizationSpec } from "vega-embed"
import { useTheme } from "@/components/theme-provider"
import { type RenderableFile, useFileText } from "./fileSource"

// Run outputs are untrusted (shared runs are visible to every user). "View
// source"/"View compiled" write the spec unescaped into a same-origin window
// and "Open in editor" posts it to `editorUrl`, so only image export is offered.
const ACTIONS: EmbedOptions["actions"] = {
  export: true,
  source: false,
  compiled: false,
  editor: false,
}

/**
 * Parse an untrusted spec, dropping `usermeta`: vega-embed deep-merges
 * `usermeta.embedOptions` over the options passed in, which would let the spec
 * re-enable the source/editor actions or set `sourceHeader`/`editorUrl`/`loader`.
 */
function parseUntrustedSpec(text: string): VisualizationSpec | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return null
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return null
  }
  const { usermeta: _usermeta, ...spec } = parsed as Record<string, unknown>
  return spec as VisualizationSpec
}

interface VegaFileProps {
  file: RenderableFile
  height?: number
  leftNegativeMargin?: number
}

const VegaFile = ({
  file,
  height = 500,
  leftNegativeMargin = 65,
}: VegaFileProps) => {
  const vega = useFileText(file)

  const { resolvedTheme } = useTheme()
  const defaultTheme = resolvedTheme === "dark" ? "dark" : undefined
  const [selectedTheme, setSelectedTheme] = useState<string | undefined>(
    defaultTheme,
  )
  const [width, setWidth] = useState<number>(500)
  const containerRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!containerRef.current) return

    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setWidth(entry.contentRect.width)
      }
    })

    resizeObserver.observe(containerRef.current)

    return () => {
      resizeObserver.disconnect()
    }
  }, [])

  // Memoised so the embed is not torn down and rebuilt on every render.
  const spec = useMemo(() => parseUntrustedSpec(vega), [vega])
  if (!spec) {
    return (
      <p className="italic text-gray-500">Could not parse Vega specification</p>
    )
  }

  const themes = [
    { value: undefined, label: "Vega" },
    { value: "carbong10", label: "Carbon G10" },
    { value: "carbong100", label: "Carbon G100" },
    { value: "dark", label: "Dark" },
    { value: "excel", label: "Excel" },
    { value: "fivethirtyeight", label: "FiveThirtyEight" },
    { value: "ggplot2", label: "ggplot2" },
    { value: "googlecharts", label: "Google Charts" },
    { value: "latimes", label: "LA Times" },
    { value: "powerbi", label: "Power BI" },
    { value: "quartz", label: "Quartz" },
    { value: "urbaninstitute", label: "Urban Institute" },
    { value: "vox", label: "Vox" },
  ]

  return (
    <div className="flex flex-col items-start gap-3">
      <select
        value={selectedTheme}
        onChange={(e) => setSelectedTheme(e.target.value)}
        className="h-9 max-w-[300px] rounded-md border bg-background px-3"
      >
        {themes.map((theme) => (
          <option key={theme.value} value={theme.value}>
            {theme.label}
          </option>
        ))}
      </select>
      <div ref={containerRef} className="w-full">
        <VegaEmbed
          spec={spec}
          options={{
            actions: ACTIONS,
            // Evaluate spec expressions with vega-embed's bundled interpreter
            // instead of compiling them to JavaScript via `Function`.
            ast: true,
            padding: 10,
            width: width - leftNegativeMargin,
            height: height,
            theme: selectedTheme as NonNullable<
              VegaEmbedProps["options"]
            >["theme"],
          }}
        />
      </div>
    </div>
  )
}

export default VegaFile
