import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link, useLocation } from "@tanstack/react-router"
import { Suspense } from "react"
import { ErrorBoundary } from "react-error-boundary"
import { BsFileEarmarkText } from "react-icons/bs"
import { HiOutlineDocument, HiOutlineFolder } from "react-icons/hi"
import { HiCalendarDays, HiOutlinePlay, HiOutlineTag } from "react-icons/hi2"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"
import { humanReadableFileSize } from "@/lib/format"
import type { FileDetailPublic } from "../../../client"
import { readFileOptions } from "../../../client/@tanstack/react-query.gen"
import AccessError from "../../../components/Common/AccessError"
import DeleteFileButton from "../../../components/Files/DeleteFileButton"
import DownloadAllFilesButton from "../../../components/Files/DownloadAllFilesButton"
import DownloadFileButton from "../../../components/Files/DownloadFileButton"
import EditableFileName from "../../../components/Files/EditableFileName"
import FileSourceRunLink from "../../../components/Files/FileSourceRunLink"
import FileRenderer, {
  PreviewLoading,
} from "../../../components/Render/FileRenderer"
import { portalRenderable } from "../../../components/Render/portalFileLoader"
import SendNewickToTrakkaButton from "../../../components/Render/SendNewickToTrakkaButton"
import useAuth from "../../../hooks/useAuth"
import { humanReadableDate } from "../../../utils"

export const Route = createFileRoute("/_layout/files/$fileId")({
  component: FileDetail,
  validateSearch: (search: Record<string, unknown>) => ({
    groupId: (search.groupId as string) || undefined,
  }),
})

function FileMetadata({
  file,
  groupId,
}: {
  file: FileDetailPublic
  groupId?: string
}) {
  const items: Array<{
    icon: React.ReactNode
    title: string
    value: React.ReactNode
  }> = [
    {
      icon: file.is_group ? <HiOutlineFolder /> : <HiOutlineDocument />,
      title: "Type",
      value: (
        <Badge>
          {file.is_group
            ? `${file.file_type} (group of ${file.children?.length ?? 0})`
            : file.file_type === "pair"
              ? "paired-end reads"
              : file.file_type || "Unknown"}
        </Badge>
      ),
    },
    ...(file.size
      ? [
          {
            icon: <BsFileEarmarkText />,
            title: "Size",
            value: <span>{humanReadableFileSize(file.size)}</span>,
          },
        ]
      : []),
    {
      icon: <HiCalendarDays />,
      title: "Created",
      value: <span>{humanReadableDate(file.created_at)}</span>,
    },
    ...(file.source_run
      ? [
          {
            icon: <HiOutlinePlay />,
            title: "Run",
            value: <FileSourceRunLink file={file} groupId={groupId} />,
          },
        ]
      : []),
    ...(file.tags?.length
      ? [
          {
            icon: <HiOutlineTag />,
            title: "Tags",
            value: (
              <div className="flex flex-wrap gap-2">
                {file.tags.map((tag) => (
                  <Badge
                    key={tag}
                    className="bg-cyan-100 text-cyan-800 hover:bg-cyan-100"
                  >
                    {tag}
                  </Badge>
                ))}
              </div>
            ),
          },
        ]
      : []),
    ...(file.is_group && file.children?.length
      ? [
          {
            icon: <HiOutlineFolder />,
            title: "Contents",
            value: (
              <div className="flex flex-col items-stretch gap-1">
                {file.children.map((child) => (
                  <div key={child.id} className="flex justify-between gap-4">
                    <Link
                      className="underline underline-offset-2 hover:text-primary"
                      to="/files/$fileId"
                      params={{ fileId: child.id }}
                      search={{ groupId: file.id }}
                    >
                      {child.name}
                    </Link>
                    <Badge variant="secondary">{child.file_type}</Badge>
                  </div>
                ))}
              </div>
            ),
          },
        ]
      : []),
  ]
  return (
    <div className="flex flex-col">
      {items.map(({ icon, title, value }) => (
        <div key={title} className="mb-3 flex items-start">
          <div className="w-32 shrink-0">
            <div className="flex items-center">
              {icon}
              <span className="ml-2">{title}</span>
            </div>
          </div>
          <div className="flex items-center">{value}</div>
        </div>
      ))}
    </div>
  )
}

function FileDetailSkeleton() {
  return (
    <div className="w-full max-w-5xl space-y-4 justify-self-center px-2">
      <Skeleton className="h-5 w-40" />
      <Skeleton className="h-10 w-full" />
      <Skeleton className="h-[200px] w-full" />
    </div>
  )
}

function FileDetailContent() {
  const { fileId } = Route.useParams()
  const { groupId } = Route.useSearch()
  const origin = useLocation({
    select: (location) => location.state.fileOrigin,
  })
  const { user } = useAuth()
  const { data: file, isPending } = useQuery({
    ...readFileOptions({ path: { id: fileId } }),
    throwOnError: true,
  })

  if (isPending || !file) {
    return <FileDetailSkeleton />
  }

  // A file reached through a shared run is readable, not the reader's to
  // change, so offering rename/delete there would only fail.
  const isOwner = file.owner_id === user?.id

  return (
    <div className="w-full max-w-5xl justify-self-center overflow-x-hidden px-2">
      <div className="flex items-center justify-between gap-2">
        {origin?.kind === "run" ? (
          <Link
            to="/runs/$runid"
            params={{ runid: origin.runId }}
            className="font-semibold hover:text-primary"
          >
            ← Back to {origin.runName ?? origin.runId.split("-")[0]}
          </Link>
        ) : groupId ? (
          <Link
            to="/files/$fileId"
            params={{ fileId: groupId }}
            search={{ groupId: undefined }}
            className="font-semibold hover:text-primary"
          >
            ← Back to Group
          </Link>
        ) : (
          <Link to="/files" className="font-semibold hover:text-primary">
            ← Back to My Files
          </Link>
        )}
        <div className="flex gap-2">
          {file.is_group ? (
            <DownloadAllFilesButton files={[file]} zipFileName={file.name} />
          ) : (
            <DownloadFileButton file={file} size="sm" />
          )}
          {isOwner && <DeleteFileButton file={file} />}
        </div>
      </div>
      <div className="mt-1 mb-2 flex items-start border-b">
        <EditableFileName key={file.name} file={file} editable={isOwner} />
      </div>
      <div className="mt-4 mb-2">
        <FileMetadata file={file} groupId={groupId} />
      </div>
      {!file.is_group && (
        <div className="mb-2">
          <h2 className="mb-4 text-lg font-semibold">Preview</h2>
          <Suspense fallback={<PreviewLoading />}>
            <FileRenderer
              file={portalRenderable(file)}
              newickActions={(newick) => (
                <SendNewickToTrakkaButton newick={newick} />
              )}
            />
          </Suspense>
        </div>
      )}
      {file.is_group && (
        <>
          <h2 className="mt-6 mb-4 text-lg font-semibold">Group Contents</h2>
          <p className="mb-4 text-gray-600">
            This is a file group containing {file.children?.length || 0} files.
          </p>
        </>
      )}
    </div>
  )
}

function FileDetail() {
  return (
    <div className="w-full">
      <ErrorBoundary
        fallbackRender={({ error }) => (
          <AccessError error={error} backTo="/files" backLabel="My Files" />
        )}
      >
        <FileDetailContent />
      </ErrorBoundary>
    </div>
  )
}

export default FileDetail
