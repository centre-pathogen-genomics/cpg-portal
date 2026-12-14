import { Folder, FolderOpen } from "lucide-react"
import { Button } from "@/components/ui/button"
import { fileName, humanReadableFileSize } from "@/lib/format"
import type { RunFile } from "../contracts"
import { openPath, revealPath } from "../lib/desktop"

function RunFileRow({ file }: { file: RunFile }) {
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-3 transition-colors hover:bg-muted/40">
      <p className="min-w-0 truncate font-mono text-sm" title={file.path}>
        {fileName(file.path)}
      </p>
      <div className="flex items-center gap-x-3">
        <p className="text-muted-foreground text-xs whitespace-nowrap">
          {humanReadableFileSize(file.size)}
        </p>
        <div className="flex gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => openPath(file.path)}
          >
            Open
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => revealPath(file.path)}
          >
            Show in folder
          </Button>
        </div>
      </div>
    </li>
  )
}

/**
 * What the run produced, one row per file, like the portal's Files section.
 * A group target's files are listed together under the group's name.
 * The content itself is shown next door, under Results.
 */
export function RunFiles({
  files,
  onOpenOutputFolder,
}: {
  files: RunFile[]
  onOpenOutputFolder?: () => void
}) {
  const groups = new Map<string, RunFile[]>()
  const loose: RunFile[] = []
  for (const file of files) {
    if (!file.group) {
      loose.push(file)
      continue
    }
    const members = groups.get(file.group)
    if (members) members.push(file)
    else groups.set(file.group, [file])
  }

  return (
    <section className="grid gap-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xl font-semibold">Files</h2>
        {onOpenOutputFolder && (
          <button
            type="button"
            className="hover:text-primary flex items-center gap-1 font-semibold whitespace-nowrap text-sm"
            onClick={onOpenOutputFolder}
          >
            <FolderOpen className="size-4" />
            Open output folder
          </button>
        )}
      </div>
      {files.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          No output files were recorded for this run.
        </p>
      ) : (
        <div className="grid gap-3">
          {loose.length > 0 && (
            <ul className="grid gap-2">
              {loose.map((file, index) => (
                <RunFileRow key={`${file.path}-${index}`} file={file} />
              ))}
            </ul>
          )}
          {[...groups].map(([name, members]) => (
            <div
              key={name}
              className="grid gap-2 rounded-lg border border-dashed p-3"
            >
              <p className="flex items-center gap-1 font-semibold text-sm">
                <Folder className="size-4" />
                {name}
                <span className="font-normal text-muted-foreground">
                  ({members.length})
                </span>
              </p>
              <ul className="grid gap-2">
                {members.map((file, index) => (
                  <RunFileRow key={`${file.path}-${index}`} file={file} />
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
