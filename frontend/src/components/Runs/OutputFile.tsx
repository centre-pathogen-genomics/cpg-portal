import { Link } from "@tanstack/react-router"
import { HiOutlineDocument, HiOutlineFolder } from "react-icons/hi2"
import { humanReadableFileSize } from "@/lib/format"
import type { FilePublic } from "../../client"
import CopyFileButton from "../Files/CopyFileButton"
import DownloadFileButton from "../Files/DownloadFileButton"
import SaveFileButton from "../Files/SaveFileButton"

interface OutputFileProps {
  file: FilePublic
  runId: string
  runName?: string | null
  copyFile?: boolean
}

function OutputFile({ file, runId, runName, copyFile }: OutputFileProps) {
  const isGroup = file.is_group
  const memberCount = file.children?.length ?? 0
  const typeLabel = file.file_type || "unknown"
  return (
    <div className="overflow-hidden rounded-lg border p-2">
      <div className="flex items-center gap-2">
        {isGroup ? (
          <HiOutlineFolder className="size-8" />
        ) : (
          <HiOutlineDocument className="size-8" />
        )}
        <div className="flex flex-col items-start justify-start">
          <div className="flex gap-2">
            <h3 className="text-sm font-semibold">
              <Link
                to="/files/$fileId"
                params={{ fileId: file.id }}
                search={{ groupId: undefined }}
                state={{
                  fileOrigin: { kind: "run", runId, runName: runName ?? null },
                }}
                className="hover:underline"
              >
                {file.name}{" "}
                <span className="font-normal text-muted-foreground">
                  ({typeLabel}
                  {isGroup ? `, group of ${memberCount}` : ""})
                </span>
              </Link>
            </h3>
          </div>
          <div className="flex min-w-[300px] gap-2">
            <DownloadFileButton
              size="xs"
              file={file}
              fileSize={
                file.size ? humanReadableFileSize(file.size) : "Unknown size"
              }
            />
            {copyFile ? (
              <CopyFileButton fileId={file.id} size="xs" />
            ) : (
              <SaveFileButton
                size="xs"
                fileId={file.id}
                runId={runId}
                saved={file.saved ?? false}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export default OutputFile
