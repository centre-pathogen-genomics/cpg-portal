import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useNavigate } from "@tanstack/react-router"
import { FaRegSave } from "react-icons/fa"
import { HiCheckCircle } from "react-icons/hi"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import type { RunPublic } from "../../client"
import {
  readRunQueryKey,
  saveFileMutation,
} from "../../client/@tanstack/react-query.gen"
import useCustomToast from "../../hooks/useCustomToast"

interface SaveFileButtonProps {
  fileId: string
  runId: string
  saved: boolean
  size?: "xs" | "sm" | "md" | "lg"
}

const SaveFileButton = ({
  fileId,
  runId,
  saved,
  size,
}: SaveFileButtonProps) => {
  const showToast = useCustomToast()
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const saveFile = useMutation({
    ...saveFileMutation(),
    onSuccess: (file) => {
      queryClient.setQueryData<RunPublic>(
        readRunQueryKey({ path: { id: runId } }),
        (run) =>
          run && {
            ...run,
            files: run.files.map((output) =>
              output.id === file.id ? file : output,
            ),
          },
      )
      queryClient.invalidateQueries({ queryKey: ["files"] })
      queryClient.invalidateQueries({ queryKey: ["files-count"] })
      queryClient.invalidateQueries({ queryKey: [{ _id: "getFilesStats" }] })
      showToast("Success", "File saved successfully.", "success")
    },
    onError: () => {
      showToast("Error", "An error occurred while saving the file.", "error")
    },
  })

  return saved ? (
    <Badge className="cursor-pointer bg-green-100 p-1 text-green-700 hover:bg-green-100">
      <HiCheckCircle />
      <b className="text-xs">
        Saved to{" "}
        <button
          type="button"
          className="underline"
          onClick={() => navigate({ to: "/files" })}
        >
          My Files
        </button>
      </b>
    </Badge>
  ) : (
    <Button
      size={size === "xs" ? "sm" : size === "md" ? "default" : size}
      className={size === "xs" ? "h-6 px-2 text-xs" : undefined}
      disabled={saveFile.isPending}
      onClick={() => saveFile.mutate({ path: { id: fileId } })}
    >
      <FaRegSave /> Save to My Files
    </Button>
  )
}

export default SaveFileButton
