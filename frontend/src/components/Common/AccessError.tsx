import { Link } from "@tanstack/react-router"
import { Button } from "@/components/ui/button"
import { getApiStatus } from "@/lib/apiError"

interface AccessErrorProps {
  error: unknown
  /** Route listing what the visitor can reach, as a way out of a dead link. */
  backTo: "/runs" | "/files"
  backLabel: string
}

/**
 * What a run or file page shows when its data cannot be fetched. A link from a
 * report made for a run that is no longer shared lands here: the backend
 * answers 400 for "not yours" and 404 for "gone", and the visitor is told
 * which it was instead of seeing the transport error.
 */
const AccessError = ({ error, backTo, backLabel }: AccessErrorProps) => {
  const status = getApiStatus(error)
  const forbidden = status === 400 || status === 403
  const missing = status === 404

  const title = forbidden
    ? "You don't have permission to view this page"
    : missing
      ? "This page is not available"
      : "Something went wrong"
  const detail = forbidden
    ? "It belongs to a run that is not shared with you. Ask the run's owner to share it."
    : missing
      ? "The run or file may have been deleted."
      : error instanceof Error
        ? error.message
        : String(error)

  return (
    <div
      className="w-full max-w-5xl justify-self-center px-2 py-10"
      data-testid="access-error"
    >
      <h1 className="mb-2 font-semibold text-2xl">{title}</h1>
      <p className="mb-6 text-muted-foreground">{detail}</p>
      <Link to={backTo}>
        <Button variant="outline">{backLabel}</Button>
      </Link>
    </div>
  )
}

export default AccessError
