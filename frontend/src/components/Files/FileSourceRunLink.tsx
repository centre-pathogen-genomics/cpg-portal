import { Link } from "@tanstack/react-router"
import type { FileDetailPublic } from "@/client"
import { cn } from "@/lib/utils"

export default function FileSourceRunLink({
  file,
  groupId,
  className,
}: {
  file: FileDetailPublic
  groupId?: string
  className?: string
}) {
  const run = file.source_run
  if (!run) return null
  const label = run.name ?? run.id.split("-")[0]

  return (
    <Link
      to="/runs/$runid"
      params={{ runid: run.id }}
      state={{
        runOrigin: {
          kind: "file",
          fileId: file.id,
          fileName: file.name,
          groupId,
        },
      }}
      className={cn(
        "underline underline-offset-2 hover:text-primary",
        className,
      )}
      title={label}
    >
      {label}
    </Link>
  )
}
