import type { ReactNode } from "react"

export interface ReportTabItem {
  id: string
  label: string
  content: ReactNode
}

/**
 * Tabs for the saved report. Panels are all rendered (and laid out) while the
 * report is being serialised; the report runtime hides the inactive ones when
 * it opens the file, so previews get a real width before they are captured.
 */
function ReportTabs({
  items,
  initial,
}: {
  items: ReportTabItem[]
  initial?: string
}) {
  const first = initial ?? items[0]?.id
  return (
    <div className="report-tabs" data-report-tabs>
      <div className="report-tablist" role="tablist">
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={`report-tab-${item.id}`}
            aria-controls={`report-panel-${item.id}`}
            aria-selected={item.id === first}
            tabIndex={item.id === first ? 0 : -1}
            data-report-tab={item.id}
            data-state={item.id === first ? "active" : "inactive"}
            className="report-tab"
          >
            {item.label}
          </button>
        ))}
      </div>
      {items.map((item) => (
        <div
          key={item.id}
          role="tabpanel"
          id={`report-panel-${item.id}`}
          aria-labelledby={`report-tab-${item.id}`}
          data-report-panel={item.id}
          data-state={item.id === first ? "active" : "inactive"}
          className="report-tab-panel"
        >
          {item.content}
        </div>
      ))}
    </div>
  )
}

export default ReportTabs
