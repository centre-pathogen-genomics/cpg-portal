import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useNavigate } from "@tanstack/react-router"
import { useRef, useState } from "react"
import { CopyToClipboard } from "react-copy-to-clipboard"
import { FiShare2 } from "react-icons/fi"
import {
  HiHashtag,
  HiOutlineLightningBolt,
  HiOutlineStatusOnline,
  HiOutlineTag,
} from "react-icons/hi"
import {
  HiCalendarDays,
  HiOutlineCircleStack,
  HiOutlineClock,
  HiOutlineCpuChip,
  HiOutlinePencilSquare,
  HiOutlinePlus,
  HiOutlineUser,
} from "react-icons/hi2"
import { IoIosCheckmarkCircleOutline, IoIosCopy } from "react-icons/io"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"
import type { RunPublic } from "../../client"
import {
  readRunQueryKey,
  updateRunNotesMutation,
} from "../../client/@tanstack/react-query.gen"
import useCustomToast from "../../hooks/useCustomToast"
import useRunToolVersion from "../../hooks/useRunToolVersion"
import { handleError, humanReadableDateTime } from "../../utils"
import ParamTag from "./ParamTag"
import RunRuntime from "./RunTime"
import StatusBadge from "./StatusBadge"

function Parameters({ params }: { params: Record<string, any> }) {
  return (
    <div className="flex flex-wrap">
      {Object.keys(params)
        .filter((key) => params[key] !== null)
        .map((key) => (
          <div key={key} className="my-1 mr-1">
            <ParamTag param={key} value={params[key]} />
          </div>
        ))}
    </div>
  )
}

function RunNotes({ run, editable }: { run: RunPublic; editable: boolean }) {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState("")
  // Escape drops the edit, so the blur it causes must not save it.
  const cancelRef = useRef(false)
  const mutation = useMutation({
    ...updateRunNotesMutation(),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: readRunQueryKey({ path: { id: run.id } }),
      }),
    onError: (error) => handleError(error, showToast),
  })

  const startEditing = () => {
    cancelRef.current = false
    setDraft(run.notes ?? "")
    setEditing(true)
  }

  // Auto-save: leaving the field commits, an empty value clears the note.
  const commit = () => {
    setEditing(false)
    if (cancelRef.current) {
      cancelRef.current = false
      return
    }
    if (draft.trim() === (run.notes ?? "")) return
    mutation.mutate({ path: { id: run.id }, body: { notes: draft } })
  }

  return (
    <div
      className={cn(
        "mb-3 flex",
        run.notes || editing ? "items-start" : "items-center",
      )}
    >
      <div className="w-32 shrink-0">
        <div className="flex items-center">
          <HiOutlinePencilSquare />
          <span className="ml-2">Notes</span>
        </div>
      </div>
      <div className="min-w-0 flex-1">
        {editing ? (
          <Textarea
            value={draft}
            autoFocus
            rows={4}
            placeholder="Add notes about this run…"
            onChange={(event) => setDraft(event.target.value)}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                cancelRef.current = true
                event.currentTarget.blur()
              }
              if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                event.preventDefault()
                event.currentTarget.blur()
              }
            }}
          />
        ) : run.notes ? (
          <button
            type="button"
            disabled={!editable}
            aria-label="Edit notes"
            onClick={startEditing}
            className="block w-full text-left disabled:cursor-default"
          >
            <span className="block whitespace-pre-wrap break-words">
              {run.notes}
            </span>
            {mutation.isPending && (
              <span className="mt-1 block text-muted-foreground text-xs">
                Saving…
              </span>
            )}
          </button>
        ) : editable ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-label="Add notes"
            onClick={startEditing}
          >
            <HiOutlinePlus />
            Add
          </Button>
        ) : (
          <span className="text-muted-foreground">None</span>
        )}
      </div>
    </div>
  )
}

function RunMetadata({
  run,
  editable = false,
}: {
  run: RunPublic
  editable?: boolean
}) {
  const navigate = useNavigate()
  // Where the tool name leads: the version this run used.
  const toolVersion = useRunToolVersion(run)
  const [copied, setCopied] = useState(false)
  const copy = () => {
    toast.success("Run URL copied to clipboard!")
    setCopied(true)
    setTimeout(() => setCopied(false), 3000)
  }

  const items: Array<{
    icon: React.ReactNode
    title: string
    value: React.ReactNode
  }> = [
    {
      icon: <HiOutlineStatusOnline />,
      title: "Status",
      value: <StatusBadge status={run.status} />,
    },
    {
      icon: <HiOutlineLightningBolt />,
      title: "Tool",
      value: (
        <button
          type="button"
          className="underline underline-offset-2 hover:text-primary"
          onClick={() =>
            navigate({
              to: "/tools/$name",
              params: { name: run.tool.name },
              search: toolVersion ? { version: toolVersion } : {},
              resetScroll: true,
            })
          }
        >
          {run.tool_version
            ? `${run.tool.name} (v${run.tool_version})`
            : run.tool.name}
        </button>
      ),
    },
    {
      icon: <HiOutlineTag />,
      title: "Parameters",
      value: <Parameters params={run.params} />,
    },
    {
      icon: <HiOutlineCpuChip />,
      title: "CPUs",
      value: `${run.cpus}`,
    },
    {
      icon: <HiCalendarDays />,
      title: "Started",
      value: humanReadableDateTime(run.started_at || ""),
    },
    {
      icon: <HiOutlineClock />,
      title: "Runtime",
      value: (
        <RunRuntime
          started_at={run.started_at ?? null}
          finished_at={run.finished_at ?? null}
          status={run.status}
        />
      ),
    },
  ]

  // The exact database versions the run mounted, so its provenance is visible
  // without opening the command.
  if (run.data?.length)
    items.push({
      icon: <HiOutlineCircleStack />,
      title: "Databases",
      value: (
        <div className="flex flex-wrap gap-1">
          {run.data.map((selection) => (
            <Badge
              key={`${selection.name}-${selection.version_id}`}
              variant="outline"
            >
              {selection.name} v{selection.version}
            </Badge>
          ))}
        </div>
      ),
    })

  if (run.shared)
    items.push({
      icon: <FiShare2 />,
      title: "Shared",
      value: (
        <div className="flex items-center">
          <Badge className="bg-green-100 text-green-700 hover:bg-green-100">
            Anyone
          </Badge>
          <CopyToClipboard text={window.location.href} onCopy={copy}>
            <Button
              aria-label="Copy run URL to clipboard"
              size="icon-sm"
              variant="ghost"
            >
              {copied ? (
                <IoIosCheckmarkCircleOutline className="text-green-600" />
              ) : (
                <IoIosCopy className="text-gray-500" />
              )}
            </Button>
          </CopyToClipboard>
        </div>
      ),
    })
  if (run.shared && run.owner_name)
    items.push({
      icon: <HiOutlineUser />,
      title: "Owner",
      value: <span>{run.owner_name}</span>,
    })
  if (run.tags?.length)
    items.push({
      icon: <HiHashtag />,
      title: "Tags",
      value: (
        <>
          {run.tags.map((tag) => (
            <Badge
              key={tag}
              className="mr-1 bg-cyan-100 text-cyan-800 hover:bg-cyan-100"
            >
              {tag}
            </Badge>
          ))}
        </>
      ),
    })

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
      <RunNotes run={run} editable={editable} />
    </div>
  )
}

export default RunMetadata
