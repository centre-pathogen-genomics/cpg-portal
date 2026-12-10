/**
 * Turn a rendered run report into one standalone HTML document.
 *
 * The report is the portal's own renderers, mounted off screen, so its assets
 * arrive as blob URLs and canvas bitmaps. A saved report must open without the
 * portal, so this replaces every asset with a data URL, rewrites in-app links
 * to absolute portal links, and inlines the stylesheet the page was drawn with.
 *
 * Chart, tree and sequence previews also carry their viewer payloads; the
 * inline runtime rebuilds them as live viewers, and the rendered preview is
 * what the report falls back to when scripting is unavailable.
 */
import { buildReportRuntime, type ReportViewerKind } from "./reportRuntime"

/** Wait for the browser to paint its next frame. */
export const nextFrame = (): Promise<void> =>
  new Promise((resolve) => requestAnimationFrame(() => resolve()))

const blobToDataUrl = (blob: Blob): Promise<string> =>
  new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })

/** The report is done when every preview has drawn: no spinner left, every
    image loaded, every canvas rasterised. */
export function isReportReady(container: HTMLElement): boolean {
  if (container.querySelector('[role="status"]')) return false
  for (const image of container.querySelectorAll("img")) {
    if (!image.complete) return false
  }
  for (const canvas of container.querySelectorAll("canvas")) {
    if (!canvas.width || !canvas.height) return false
  }
  return true
}

/**
 * Wait until the previews settle. Renderers fetch and draw asynchronously, so
 * readiness is checked after the DOM has been stable for a moment. On timeout
 * the caller still gets a document: whatever failed to draw is left out.
 */
export async function waitForReportReady(
  container: HTMLElement,
  timeoutMs = 30_000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs
  let lastSize = -1
  let stableSince = Date.now()
  while (Date.now() < deadline) {
    await nextFrame()
    // The report itself is a lazy chunk: nothing is ready before it mounts.
    if (!container.querySelector(".report-root")) {
      await new Promise<void>((resolve) => setTimeout(resolve, 100))
      continue
    }
    const size = container.querySelectorAll("*").length
    const now = Date.now()
    if (size !== lastSize) {
      lastSize = size
      stableSince = now
    } else if (now - stableSince > 500 && isReportReady(container)) {
      return
    }
    await new Promise<void>((resolve) => setTimeout(resolve, 100))
  }
}

/** Replace each canvas with the bitmap it painted. Canvases hold their pixels
    outside the DOM, so the clone alone cannot carry them. */
function inlineCanvases(live: Element, cloned: Element): void {
  const liveChildren = Array.from(live.children)
  const clonedChildren = Array.from(cloned.children)
  // A structural mismatch means the render changed under us; leave that
  // subtree alone rather than drawing the wrong bitmap.
  if (liveChildren.length !== clonedChildren.length) return
  clonedChildren.forEach((clonedChild, index) => {
    const liveChild = liveChildren[index]
    if (liveChild.tagName === "CANVAS") {
      const canvas = liveChild as HTMLCanvasElement
      const image = document.createElement("img")
      image.alt = "Visualisation"
      try {
        image.src = canvas.toDataURL("image/png")
      } catch {
        // A canvas that cannot be read still marks its place in the report.
      }
      image.className = clonedChild.className
      image.setAttribute("width", String(canvas.width))
      image.setAttribute("height", String(canvas.height))
      image.style.maxWidth = "100%"
      clonedChild.replaceWith(image)
      return
    }
    inlineCanvases(liveChild, clonedChild)
  })
}

const BLOB_SELECTOR = '[src^="blob:"], [href^="blob:"]'

/** Fetch the bytes behind every blob URL once, then point each element at an
    equivalent data URL. */
async function inlineBlobUrls(root: HTMLElement): Promise<void> {
  const urls = new Set<string>()
  for (const element of root.querySelectorAll<HTMLElement>(BLOB_SELECTOR)) {
    const url = element.getAttribute("src") ?? element.getAttribute("href")
    if (url?.startsWith("blob:")) urls.add(url)
  }

  const dataUrls = new Map<string, string>()
  await Promise.all(
    [...urls].map(async (url) => {
      try {
        const response = await fetch(url)
        dataUrls.set(url, await blobToDataUrl(await response.blob()))
      } catch {
        // A failed asset is dropped below; the rest of the report still saves.
      }
    }),
  )

  for (const element of root.querySelectorAll<HTMLElement>(BLOB_SELECTOR)) {
    const attribute = element.hasAttribute("src") ? "src" : "href"
    const url = element.getAttribute(attribute)
    if (!url) continue
    const dataUrl = dataUrls.get(url)
    if (dataUrl) {
      element.setAttribute(attribute, dataUrl)
    } else if (element.tagName === "A") {
      element.removeAttribute("href")
    } else {
      element.remove()
    }
  }
}

/** Links inside the report lead back to the portal that made it. */
function absolutiseLinks(root: HTMLElement, origin: string): void {
  const base = origin.replace(/\/+$/, "")
  for (const link of root.querySelectorAll<HTMLAnchorElement>("a[href]")) {
    const href = link.getAttribute("href") ?? ""
    if (href.startsWith("/") && !href.startsWith("//")) {
      link.setAttribute("href", `${base}${href}`)
    }
  }
}

/** The stylesheet the page is drawn with, captured as text. */
async function collectStyles(): Promise<string> {
  const parts: string[] = []
  for (const link of document.querySelectorAll<HTMLLinkElement>(
    'link[rel="stylesheet"]',
  )) {
    try {
      const url = new URL(link.href, location.href)
      if (url.origin !== location.origin) continue
      parts.push(await (await fetch(url.href)).text())
    } catch {
      // A stylesheet that cannot be read must not fail the export.
    }
  }
  for (const style of document.querySelectorAll<HTMLStyleElement>("style")) {
    parts.push(style.textContent ?? "")
  }
  return parts.join("\n")
}

const escapeHtml = (value: string) =>
  value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")

/** Kept after Tailwind: the saved page is a document, not an app. */
const REPORT_CSS = `
  /* The app shell pins the document to one viewport; a report scrolls. */
  html, body {
    margin: 0;
    height: auto;
    overflow: visible;
    background: var(--background);
    color: var(--foreground);
  }
  .report-root { max-width: 1000px; margin: 0 auto; padding: 24px; }
  .report-root img, .report-root svg { max-width: 100%; height: auto; }
  .report-root .vega-embed { max-width: 100%; }
  .report-toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
  .report-toolbar select {
    height: 36px;
    max-width: 320px;
    padding: 0 8px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--background);
    color: var(--foreground);
  }
  .report-tree { width: 100%; }
  .report-tablist {
    display: flex;
    gap: 16px;
    overflow-x: auto;
    padding-bottom: 8px;
    margin-bottom: 16px;
    border-bottom: 1px solid var(--border);
    scrollbar-width: thin;
  }
  .report-tab {
    padding: 4px 2px;
    border: 0;
    border-bottom: 2px solid transparent;
    background: none;
    color: var(--muted-foreground);
    font: inherit;
    font-size: 14px;
    white-space: nowrap;
    cursor: pointer;
  }
  .report-tab[data-state="active"] {
    color: var(--foreground);
    border-bottom-color: var(--primary);
    font-weight: 600;
  }
  .report-tab:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }
  .report-tab-panel { padding-top: 4px; }
  .report-table-wrap { overflow-x: auto; }
  .report-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 14px;
  }
  .report-table th,
  .report-table td {
    padding: 8px 12px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: top;
  }
  .report-table th {
    background: var(--muted);
    color: var(--muted-foreground);
    font-weight: 600;
  }
  .report-pagination {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 12px;
    padding: 8px 0;
    color: var(--muted-foreground);
    font-size: 13px;
  }
  .report-pagination button {
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--background);
    color: var(--foreground);
    font: inherit;
    cursor: pointer;
  }
  .report-pagination button:disabled {
    opacity: 0.5;
    cursor: default;
  }
  @media print {
    .report-root { max-width: none; padding: 0; }
    .report-block { break-inside: avoid; }
  }
`

export interface ReportDocumentOptions {
  /** The portal the report came from, e.g. https://portal.example.org */
  origin: string
  title: string
}

export async function serializeRunReport(
  container: HTMLElement,
  { origin, title }: ReportDocumentOptions,
): Promise<string> {
  const clone = container.cloneNode(true) as HTMLElement
  inlineCanvases(container, clone)
  await inlineBlobUrls(clone)
  absolutiseLinks(clone, origin)
  for (const script of clone.querySelectorAll("script")) script.remove()

  const kinds = new Set<ReportViewerKind>()
  for (const node of clone.querySelectorAll<HTMLElement>(
    "[data-report-viewer]",
  )) {
    const kind = node.dataset.reportViewer
    if (kind === "vega" || kind === "newick" || kind === "seqviz") {
      kinds.add(kind)
    }
  }
  if (clone.querySelector("[data-report-table]")) kinds.add("table")

  // The live report lays every tab panel out so previews get a real width.
  // The saved document starts on the active tab and lets the runtime open the
  // rest.
  for (const panel of clone.querySelectorAll<HTMLElement>(
    "[data-report-panel]",
  )) {
    if (panel.dataset.state !== "active") panel.hidden = true
  }

  const [css, runtime] = await Promise.all([
    collectStyles(),
    buildReportRuntime(kinds),
  ])
  const htmlClass = document.documentElement.className
  const bodyClass = document.body.className

  return `<!doctype html>
<html lang="${escapeHtml(document.documentElement.lang || "en")}"${
    htmlClass ? ` class="${escapeHtml(htmlClass)}"` : ""
  }>
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${escapeHtml(title)}</title>
<style>
${css}
</style>
<style>
${REPORT_CSS}
</style>
</head>
<body${bodyClass ? ` class="${escapeHtml(bodyClass)}"` : ""}>
${clone.outerHTML}
${runtime}
</body>
</html>
`
}
